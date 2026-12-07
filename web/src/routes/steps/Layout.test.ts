import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { pick } from '../../lib/testing/select'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn(), text: vi.fn() },
}))

import { api, ApiError } from '../../lib/api'
import type { BookPayload, JobRun, LayoutView, PlanBubble } from '../../lib/types'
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
  looks: '',
  animal_body: 'real' as const,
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
        ...[1, 2, 3].map((n) => ({ id: `ill-${n}`, kind: 'scene' as const, description: `Scene ${n}`, cast: [{ character_id: 'max', outfit: 'everyday' }], aspect_ratio: 1.6 })),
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
    expect(screen.getByRole('combobox', { name: 'Line 1 speaker' })).toHaveTextContent('Max')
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

  it("offers as speakers only who is in the panel's picture", async () => {
    const nobody = view()
    nobody.plan!.illustrations[0].cast = []
    show({ view: nobody })
    expect(await screen.findByRole('combobox', { name: 'Line 1 speaker' })).toHaveTextContent('Max (not in the picture)')
    expect(screen.getByRole('button', { name: 'Add a line' })).toBeDisabled()
    expect(screen.getByText('To give a line to someone else, add them to the picture first.')).toBeInTheDocument()
  })

  it('warns before a template change that makes pictures out of date, and applies it only when asked', async () => {
    const asked = { ...view(), stales: ['ill-1'], dry_run: true }
    const applied = { ...view(), stales: ['ill-1'], dry_run: false }
    vi.mocked(api.put).mockImplementation(async (_path, body) => ((body as { dry_run?: boolean }).dry_run ? asked : applied))
    show()
    await pick(await screen.findByRole('combobox', { name: 'Template, page 1' }), 'Full page with caption')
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
    await pick(select, 'Full page with caption')
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Keep the template' }))
    expect(puts()).toHaveLength(1) // only the question
    expect(select).toHaveTextContent('Image above text')
  })

  it('applies a template change that stales nothing at once, and Ctrl+Z asks again for the old one', async () => {
    // the server keeps the template it was given
    let template = 'image_above_text'
    vi.mocked(api.put).mockImplementation(async (_path, body) => {
      const sent = body as { template: string; dry_run: boolean }
      if (!sent.dry_run) template = sent.template
      const answer = view()
      answer.plan!.pages[1].template = template
      if (!sent.dry_run) vi.mocked(api.get).mockResolvedValue(answer) // the load that follows sees it too
      return { ...answer, stales: [], dry_run: sent.dry_run }
    })
    show()
    await userEvent.click(await screen.findByRole('button', { name: /Page 2/ }))
    await pick(await screen.findByRole('combobox', { name: 'Template, page 2' }), 'Image beside text')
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
    await pick(select, 'Two-page spread')
    expect(await screen.findByRole('alert')).toHaveTextContent('template spread needs a neighbour')
    expect(select).toHaveTextContent('Image above text')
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

// ------------------------------------------------------------------ focus targets (issue links)

describe('Layout focus targets', () => {
  const target = (name: string) => document.querySelector<HTMLElement>(`[data-focus="${name}"]`)

  async function open(focus: string | null = null) {
    vi.mocked(api.get).mockResolvedValue(view())
    vi.mocked(api.text).mockResolvedValue(HTML)
    render(Layout, { bookId: 'moon-rabbit', book: book(), runs: [], onbook: vi.fn(), focus })
    await screen.findByRole('heading', { name: 'Layout' })
    await screen.findByRole('list', { name: 'Pages' })
  }

  it('marks every page, front matter included, and every panel as a target', async () => {
    await open()
    for (const id of ['cover', 'title-page', 'page-1', 'page-2', 'page-3']) {
      expect(target(`page/${id}`), id).not.toBeNull()
    }
    await waitFor(() => expect(target('panel/panel-1')).not.toBeNull())
    expect(target('illustration/ill-1')).not.toBeNull()
  })

  it('a link to a front-matter page selects that sheet and puts the focus on it', async () => {
    await open('page/title-page')
    await waitFor(() => expect(api.text).toHaveBeenCalledWith('/books/moon-rabbit/preview?page=2'))
    const button = screen.getByRole('button', { name: /Title page/ })
    expect(button).toHaveAttribute('aria-current', 'true')
    await waitFor(() => expect(button).toHaveFocus())
  })

  it('a link to the cover selects the cover', async () => {
    await open('page/cover')
    await waitFor(() => expect(screen.getByRole('button', { name: /Cover/ })).toHaveAttribute('aria-current', 'true'))
    await waitFor(() => expect(screen.getByRole('button', { name: /Cover/ })).toHaveFocus())
  })

  it('a link to a panel or a picture selects its page and focuses the thing itself', async () => {
    await open('panel/panel-2')
    await waitFor(() => expect(screen.getByRole('button', { name: /Page 2/ })).toHaveAttribute('aria-current', 'true'))
    await waitFor(() => expect(target('panel/panel-2')).toHaveFocus())
    cleanup()
    await open('illustration/ill-2')
    await waitFor(() => expect(target('illustration/ill-2')).toHaveFocus())
  })

  it('a target that is not in the book leaves the first page selected', async () => {
    await open('page/page-99')
    expect(screen.getByRole('button', { name: /Page 1/ })).toHaveAttribute('aria-current', 'true')
  })
})

// ------------------------------------------------------------------------ comic bubbles

const bubbleOf = (id: number, over: Partial<PlanBubble> = {}): PlanBubble => ({
  id: `bubble-${id}`, line_index: id - 1, x: 0.1, y: 0.2, w: 0.4, h: 0.2, tail_x: 0.5, tail_y: 0.8, ...over,
})

function comicBook(readOnly = false): BookPayload {
  const payload = book(readOnly)
  payload.spec.format.kind = 'comic'
  payload.spec.format.templates = ['comic_1', 'comic_2', 'comic_3', 'comic_4']
  return payload
}

function comicView(over: Partial<LayoutView> = {}): LayoutView {
  const panel = (n: number, bubbles: PlanBubble[]) => ({
    id: `panel-${n}`, beat_ids: [`b${n}`], illustration_id: `ill-${n}`, narration: `Opis ${n}`,
    lines: bubbles.map((_b, i) => ({ speaker: 'max', text: `Kwestia ${n}.${i + 1}` })), bubbles, crop: { ...crop },
  })
  return {
    ...view(),
    plan: {
      pages: [{ id: 'page-1', template: 'comic_2', panels: [panel(1, [bubbleOf(1), bubbleOf(2, { x: 0.5, y: 0.5 })]), panel(2, [bubbleOf(3)])] }],
      illustrations: [1, 2].map((n) => ({ id: `ill-${n}`, kind: 'scene' as const, description: `Scene ${n}`, cast: [{ character_id: 'max', outfit: 'everyday' }], aspect_ratio: 1.4 })),
    },
    beats: {
      'panel-1': [{ id: 'b1', narration: 'Opis 1', lines: [{ speaker: 'max', text: 'Kwestia 1.1' }, { speaker: 'max', text: 'Kwestia 1.2' }] }],
      'panel-2': [{ id: 'b2', narration: 'Opis 2', lines: [{ speaker: 'max', text: 'Kwestia 2.1' }] }],
    },
    pages: [
      { number: 1, kind: 'cover', page_id: 'cover', side: 'right', half: null },
      { number: 2, kind: 'content', page_id: 'page-1', side: 'left', half: null },
    ],
    pictures: { 'ill-1': { path: 'images/illustration-ill-1/c1.png', status: 'fresh' }, 'ill-2': null },
    book: comicBook(),
    ...over,
  }
}

/** The preview frame of a comic page, with its two panels at known places once it has loaded. */
async function previewLoaded(): Promise<void> {
  const frame = (await screen.findByTitle(/^Preview of/)) as HTMLIFrameElement
  await waitFor(() => expect(frame.srcdoc).toBe(HTML))
  const doc = new DOMParser().parseFromString(
    '<section class="page"></section><div class="panel" data-panel-id="panel-1"></div><div class="panel" data-panel-id="panel-2"></div>',
    'text/html',
  )
  const rect = (left: number, top: number) => ({ left, top, width: 400, height: 200, right: left + 400, bottom: top + 200, x: left, y: top, toJSON: () => ({}) }) as DOMRect
  doc.querySelectorAll<HTMLElement>('.panel').forEach((el) => {
    el.getBoundingClientRect = () => (el.dataset.panelId === 'panel-1' ? rect(20, 20) : rect(20, 240))
  })
  doc.querySelector<HTMLElement>('.page')!.getBoundingClientRect = () => rect(0, 0)
  Object.defineProperty(frame, 'contentDocument', { value: doc, configurable: true })
  await fireEvent.load(frame)
}

function showComic(options: { readOnly?: boolean; view?: LayoutView } = {}) {
  vi.mocked(api.get).mockResolvedValue(options.view ?? comicView())
  vi.mocked(api.text).mockResolvedValue(HTML)
  const onbook = vi.fn()
  render(Layout, { bookId: 'moon-rabbit', book: comicBook(options.readOnly), runs: [], onbook })
  return onbook
}

const bubbleBody = (n: number, where = 'page 1, panel 1') => screen.getByRole('button', { name: new RegExp(`^Speech bubble ${n} on ${where}`) })
const bubblePuts = () => puts().filter((p) => (p.body as { bubbles?: unknown }).bubbles !== undefined)

describe('Layout, comic bubbles', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    sizeFrames()
  })

  it('puts a handle for each bubble over its own panel of the preview', async () => {
    showComic()
    await previewLoaded()
    expect(bubbleBody(1)).toBeInTheDocument()
    expect(bubbleBody(2)).toBeInTheDocument()
    expect(bubbleBody(1, 'page 1, panel 2')).toBeInTheDocument() // the third bubble, in the second panel
    expect(screen.getAllByRole('button', { name: /^Tail of speech bubble/ })).toHaveLength(3)
  })

  it('a drag saves the whole list of the panel, clamped inside it, and the preview is made again', async () => {
    const dragged = comicView()
    dragged.plan!.pages[0].panels[0].bubbles = [bubbleOf(1, { x: 0.6, y: 0.8 }), bubbleOf(2, { x: 0.5, y: 0.5 })]
    vi.mocked(api.put).mockResolvedValue(dragged)
    const onbook = showComic()
    await previewLoaded()
    const before = vi.mocked(api.text).mock.calls.length
    await fireEvent.pointerDown(bubbleBody(1), { clientX: 60, clientY: 30, pointerId: 1 })
    await fireEvent.pointerMove(bubbleBody(1), { clientX: 900, clientY: 900, pointerId: 1 })
    await fireEvent.pointerUp(bubbleBody(1), { clientX: 900, clientY: 900, pointerId: 1 })
    await waitFor(() => expect(bubblePuts()).toHaveLength(1))
    expect(bubblePuts()[0]).toEqual({
      path: '/books/moon-rabbit/layout/panels/panel-1',
      body: { bubbles: [bubbleOf(1, { x: 0.6, y: 0.8 }), bubbleOf(2, { x: 0.5, y: 0.5 })] },
    })
    await waitFor(() => expect(vi.mocked(api.text).mock.calls.length).toBeGreaterThan(before))
    expect(onbook).toHaveBeenCalled()
  })

  it('a bubble drag can be undone and redone, through the same route', async () => {
    vi.mocked(api.put).mockResolvedValue(comicView())
    showComic()
    await previewLoaded()
    await fireEvent.pointerDown(bubbleBody(1), { clientX: 60, clientY: 30, pointerId: 1 })
    await fireEvent.pointerMove(bubbleBody(1), { clientX: 100, clientY: 50, pointerId: 1 })
    await fireEvent.pointerUp(bubbleBody(1), { clientX: 100, clientY: 50, pointerId: 1 })
    await waitFor(() => expect(bubblePuts()).toHaveLength(1))
    const moved = (bubblePuts()[0].body as { bubbles: PlanBubble[] }).bubbles
    expect(moved[0]).toMatchObject({ x: 0.3, y: 0.4 })

    await userEvent.keyboard('{Control>}z{/Control}')
    await waitFor(() => expect(bubblePuts()).toHaveLength(2))
    expect(bubblePuts()[1]).toEqual({
      path: '/books/moon-rabbit/layout/panels/panel-1',
      body: { bubbles: [bubbleOf(1), bubbleOf(2, { x: 0.5, y: 0.5 })] },
    })
    await userEvent.keyboard('{Control>}{Shift>}z{/Shift}{/Control}')
    await waitFor(() => expect(bubblePuts()).toHaveLength(3))
    expect(bubblePuts()[2].body).toEqual({ bubbles: moved })
  })

  it('a bubble undo the server refuses (409) leaves the bubbles as the server has them, with the reason', async () => {
    vi.mocked(api.put).mockResolvedValueOnce(comicView())
    showComic()
    await previewLoaded()
    await fireEvent.pointerDown(bubbleBody(1), { clientX: 60, clientY: 30, pointerId: 1 })
    await fireEvent.pointerMove(bubbleBody(1), { clientX: 100, clientY: 50, pointerId: 1 })
    await fireEvent.pointerUp(bubbleBody(1), { clientX: 100, clientY: 50, pointerId: 1 })
    await waitFor(() => expect(bubblePuts()).toHaveLength(1))
    expect(bubbleBody(1).style.left).toBe('30%')

    vi.mocked(api.put).mockRejectedValueOnce(new ApiError(409, 'The text for this step is being generated right now.', { code: 'job_running' }))
    await userEvent.keyboard('{Control>}z{/Control}')
    expect(await screen.findByRole('alert')).toHaveTextContent('being generated right now')
    expect(bubbleBody(1).style.left).toBe('30%') // the server still has the dragged place
    await new Promise((r) => setTimeout(r, 700))
    expect(bubblePuts()).toHaveLength(2) // nothing left over to send the undone place later
  })

  it('a drag the server refuses (422) shows the reason and puts the bubble back', async () => {
    vi.mocked(api.put).mockRejectedValueOnce(
      new ApiError(422, 'Some values are not valid.', { detail: [{ loc: [], msg: 'panel panel-1: bubble bubble-1 line_index 0 has no matching line', page_id: 'page-1' }] }),
    )
    showComic()
    await previewLoaded()
    await fireEvent.pointerDown(bubbleBody(1), { clientX: 60, clientY: 30, pointerId: 1 })
    await fireEvent.pointerMove(bubbleBody(1), { clientX: 100, clientY: 50, pointerId: 1 })
    expect(bubbleBody(1).style.left).toBe('30%')
    await fireEvent.pointerUp(bubbleBody(1), { clientX: 100, clientY: 50, pointerId: 1 })
    expect(await screen.findByRole('alert')).toHaveTextContent('has no matching line')
    expect(bubbleBody(1).style.left).toBe('10%')
    expect(bubbleBody(1).style.top).toBe('20%')
  })

  it('a read-only book shows the bubbles but cannot move them', async () => {
    showComic({ readOnly: true })
    await previewLoaded()
    expect(bubbleBody(1)).toBeDisabled()
    expect(screen.getAllByRole('button', { name: /^Tail of speech bubble/ })[0]).toBeDisabled()
    await fireEvent.pointerDown(bubbleBody(1), { clientX: 60, clientY: 30, pointerId: 1 })
    await fireEvent.pointerMove(bubbleBody(1), { clientX: 100, clientY: 50, pointerId: 1 })
    await fireEvent.pointerUp(bubbleBody(1), { clientX: 100, clientY: 50, pointerId: 1 })
    expect(api.put).not.toHaveBeenCalled()
  })

  it('new default bubbles the server made for a changed number of lines replace the ones on screen', async () => {
    const answer = comicView()
    answer.plan!.pages[0].panels[0].bubbles = [bubbleOf(1, { x: 0.04 }), bubbleOf(2, { x: 0.52 }), bubbleOf(3, { x: 0.04, y: 0.44 })]
    answer.plan!.pages[0].panels[0].lines.push({ speaker: 'max', text: 'Kwestia 1.2' }, { speaker: 'max', text: 'Nowa' })
    vi.mocked(api.put).mockResolvedValue(answer)
    showComic()
    await previewLoaded()
    expect(screen.queryByRole('button', { name: /^Speech bubble 3 on page 1, panel 1/ })).not.toBeInTheDocument()
    await userEvent.click(screen.getAllByRole('button', { name: 'Add a line' })[0])
    await userEvent.type(screen.getAllByRole('textbox', { name: 'Line 3 text' })[0], 'Nowa')
    await userEvent.tab()
    await waitFor(() => expect(puts().some((p) => p.path.endsWith('/text'))).toBe(true))
    expect(await screen.findByRole('button', { name: /^Speech bubble 3 on page 1, panel 1/ })).toBeInTheDocument()
    expect(bubbleBody(1).style.left).toBe('4%')
  })

  it('the page list flags a comic page whose second panel has an out of date picture', async () => {
    const stale = comicView()
    stale.pictures['ill-1'] = { path: 'images/illustration-ill-1/c1.png', status: 'fresh' }
    stale.pictures['ill-2'] = { path: 'images/illustration-ill-2/c1.png', status: 'stale' }
    showComic({ view: stale })
    const page = await screen.findByRole('button', { name: /^Page 1/ })
    expect(within(page).getByText('Out of date')).toBeInTheDocument()
    // and a page whose pictures are all fresh is not flagged
    const fresh = comicView()
    fresh.pictures['ill-2'] = { path: 'images/illustration-ill-2/c1.png', status: 'fresh' }
    cleanup()
    showComic({ view: fresh })
    expect(within(await screen.findByRole('button', { name: /^Page 1/ })).queryByText('Out of date')).not.toBeInTheDocument()
  })
})

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((r) => (resolve = r))
  return { promise, resolve }
}

describe('Layout, answers that arrive out of order', () => {
  it('ends with the newest layout when an older load answers first', async () => {
    const withText = (text: string) => view({ beats: { ...view().beats, 'panel-1': [{ id: 'b1', narration: text, lines: [] }] } })
    const onbook = vi.fn()
    vi.mocked(api.get).mockResolvedValue(view())
    vi.mocked(api.text).mockResolvedValue(HTML)
    const storyRun = (done: number): JobRun => ({ run_id: 'r1', label: 'Story', state: 'running', done, total: 3, current: null, error: null, target: 'story' })
    const { rerender } = render(Layout, { bookId: 'moon-rabbit', book: book(), runs: [storyRun(0)], onbook })
    await screen.findByRole('textbox', { name: 'Narration' })
    const older = deferred<LayoutView>()
    const newer = deferred<LayoutView>()
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockReturnValueOnce(older.promise).mockReturnValueOnce(newer.promise)
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [storyRun(1)], onbook })
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [storyRun(2)], onbook })
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2))
    older.resolve(withText('Stara'))
    await new Promise((r) => setTimeout(r, 20))
    newer.resolve(withText('Nowa'))
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Narration' })).toHaveValue('Nowa'))
  })
})

describe('Layout, text typed while the follow-up load is out', () => {
  it('keeps what the author types between a template change and the load that follows it', async () => {
    vi.mocked(api.text).mockResolvedValue(HTML)
    vi.mocked(api.get).mockResolvedValue(view())
    vi.mocked(api.put).mockImplementation(async (_path, body) => ({ ...view(), stales: [], dry_run: (body as { dry_run: boolean }).dry_run }))
    render(Layout, { bookId: 'moon-rabbit', book: book(), runs: [], onbook: vi.fn() })
    const select = await screen.findByRole('combobox', { name: 'Template, page 1' })
    const after = deferred<LayoutView>()
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockReturnValue(after.promise)
    await pick(select, 'Full page with caption')
    await waitFor(() => expect(api.get).toHaveBeenCalled()) // the load that follows the change
    const field = await screen.findByRole('textbox', { name: 'Narration' })
    await userEvent.type(field, ' i dalej')
    after.resolve(view({ beats: { ...view().beats, 'panel-1': [{ id: 'b1', narration: 'Z serwera', lines: [] }] } }))
    await new Promise((r) => setTimeout(r, 30))
    expect(screen.getByRole('textbox', { name: 'Narration' })).toHaveValue('Zażółć gęślą jaźń i dalej')
    expect(screen.getByText('Unsaved changes')).toBeInTheDocument()
  })
})

describe('Layout, a save that a load overtakes', () => {
  it('drops a load that started before a save answered, and keeps the save\'s labels', async () => {
    vi.mocked(api.text).mockResolvedValue(HTML)
    vi.mocked(api.get).mockResolvedValue(view())
    const storyRun = (done: number): JobRun => ({ run_id: 'r1', label: 'Story', state: 'complete', done, total: 3, current: null, error: null, target: 'story' })
    const { rerender } = render(Layout, { bookId: 'moon-rabbit', book: book(), runs: [storyRun(0)], onbook: vi.fn() })
    const field = await screen.findByRole('textbox', { name: 'Narration' })
    const save = deferred<LayoutView>()
    vi.mocked(api.put).mockReturnValue(save.promise)
    await userEvent.type(field, '!')
    await waitFor(() => expect(api.put).toHaveBeenCalled(), { timeout: 3000 }) // the save is out
    const load = deferred<LayoutView>()
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockReturnValue(load.promise)
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [storyRun(1)], onbook: vi.fn() })
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(1))
    // the save answers first: the first page's picture is out of date
    save.resolve(view({ pictures: { ...view().pictures, 'ill-1': { path: 'images/illustration-ill-1/c1.png', status: 'stale' } } }))
    await waitFor(() => expect(screen.getAllByText('Out of date').length).toBeGreaterThan(0))
    load.resolve(view()) // older than the save's answer: nothing out of date
    await new Promise((r) => setTimeout(r, 30))
    expect(screen.getAllByText('Out of date').length).toBeGreaterThan(0)
  })
})
