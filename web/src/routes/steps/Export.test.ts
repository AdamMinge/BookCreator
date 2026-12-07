import { render, screen, waitFor, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn(), text: vi.fn() },
}))

import { api, ApiError } from '../../lib/api'
import type { BookPayload, ChecksView, CheckIssue, ExportInfo, JobRun } from '../../lib/types'
import { makePayload, makeSpec } from '../../test-fixtures'
import Export from './Export.svelte'

function book(readOnly = false): BookPayload {
  return makePayload({ spec: makeSpec({ title: 'Księga' }), read_only: readOnly, state: { current: { story: 's1', plan: 'p1' } } })
}

const staleImage: CheckIssue = {
  code: 'stale_image',
  severity: 'error',
  message: 'Page 1: the chosen picture is out of date',
  step: 'illustrations',
  target: 'illustration/ill-1',
  page_id: 'page-1',
}
const accepted: CheckIssue = { ...staleImage, code: 'accepted_image', severity: 'info', message: 'Page 2: accepted as it is', target: 'illustration/ill-2', page_id: 'page-2' }
const soft: CheckIssue = { ...staleImage, code: 'low_resolution', severity: 'warning', message: 'Page 3 will print softer', target: 'illustration/ill-3', page_id: 'page-3' }

function checks(issues: CheckIssue[], draft = false): ChecksView {
  return {
    issues: issues.map((i) => (draft && i.severity === 'error' && i.step === 'illustrations' ? { ...i, severity: 'warning' as const } : i)),
    draft,
    errors: issues.filter((i) => i.severity === 'error' && !(draft && i.step === 'illustrations')).length,
    warnings: issues.filter((i) => i.severity === 'warning' || (draft && i.severity === 'error' && i.step === 'illustrations')).length,
    export_fingerprint: 'fp1',
  }
}

const exportInfo = (over: Partial<ExportInfo> = {}): ExportInfo => ({
  name: '20261206-101500',
  dir: 'exports/20261206-101500',
  created_at: '2026-12-06T10:15:00+00:00',
  draft: false,
  files: { pdf: 'exports/20261206-101500/book.pdf', html: 'exports/20261206-101500/book.html' },
  export_fingerprint: 'fp1',
  up_to_date: true,
  issues: [],
  ...over,
})

function serve(options: { issues?: CheckIssue[]; exports?: ExportInfo[] } = {}) {
  vi.mocked(api.get).mockImplementation(async (path: string) => {
    if (path.includes('/checks')) return checks(options.issues ?? [], path.includes('draft=true'))
    if (path.endsWith('/exports')) return { exports: options.exports ?? [] }
    throw new Error(`unexpected GET ${path}`)
  })
}

function show(options: { runs?: JobRun[]; readOnly?: boolean; issues?: CheckIssue[]; exports?: ExportInfo[] } = {}) {
  serve(options)
  render(Export, { bookId: 'moon-rabbit', book: book(options.readOnly), runs: options.runs ?? [], onbook: vi.fn() })
}

const run = (over: Partial<JobRun>): JobRun => ({
  run_id: 'r1', label: 'Export', state: 'running', done: 1, total: 3, current: 'Making the PDF', error: null, target: 'export', ...over,
})

beforeEach(() => {
  vi.mocked(api.get).mockReset()
  vi.mocked(api.post).mockReset()
})

describe('Export', () => {
  it('clicking a stale picture issue goes to the Illustrations step, focused on that picture', async () => {
    window.location.hash = '#/book/moon-rabbit/export'
    show({ issues: [staleImage] })
    const link = await screen.findByRole('link', { name: /Illustrations/ })
    await userEvent.click(link)
    expect(window.location.hash).toBe('#/book/moon-rabbit/illustrations?focus=illustration%2Fill-1')
  })

  it('groups the issues, shows accepted pictures as such, and counts them', async () => {
    show({ issues: [staleImage, soft, accepted] })
    expect(await screen.findByRole('group', { name: 'Errors' })).toHaveTextContent('out of date')
    expect(screen.getByRole('group', { name: 'Warnings' })).toHaveTextContent('print softer')
    expect(screen.getByRole('group', { name: 'Accepted as is and notes' })).toHaveTextContent('Page 2: accepted as it is')
    expect(screen.getByText(/1 picture is accepted as it is/)).toBeInTheDocument()
  })

  it('a final export is blocked while there are errors, with the reason; a draft is always possible', async () => {
    vi.mocked(api.post).mockResolvedValue({ run_id: 'r1' })
    show({ issues: [staleImage] })
    const button = await screen.findByRole('button', { name: 'Export the book' })
    expect(button).toBeDisabled()
    expect(screen.getByText(/1 error must be fixed before the final export/)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('checkbox', { name: /Draft/ }))
    await waitFor(() => expect(vi.mocked(api.get).mock.calls.some(([p]) => String(p).includes('draft=true'))).toBe(true))
    const draftButton = await screen.findByRole('button', { name: 'Export a draft' })
    await waitFor(() => expect(draftButton).toBeEnabled())
    await userEvent.click(draftButton)
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/export', { draft: true, formats: ['pdf', 'html'] })
  })

  it('starts a final export when there are no errors', async () => {
    vi.mocked(api.post).mockResolvedValue({ run_id: 'r1' })
    show({ issues: [soft] })
    const button = await screen.findByRole('button', { name: 'Export the book' })
    await waitFor(() => expect(button).toBeEnabled())
    await userEvent.click(button)
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/export', { draft: false, formats: ['pdf', 'html'] })
  })

  it('shows the progress of a running export and does not start a second', async () => {
    show({ runs: [run({})] })
    expect(await screen.findByRole('progressbar', { name: 'Export progress' })).toHaveAttribute('value', '1')
    expect(screen.getByText('Making the PDF')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Export the book' })).toBeDisabled()
  })

  it('says when an export already runs on the server', async () => {
    vi.mocked(api.post).mockRejectedValue(new ApiError(409, 'An export is already running. Wait for it to finish.', { code: 'job_running' }))
    show()
    const button = await screen.findByRole('button', { name: 'Export the book' })
    await waitFor(() => expect(button).toBeEnabled())
    await userEvent.click(button)
    expect(await screen.findByRole('alert')).toHaveTextContent('already running')
  })

  it('shows a failed export with its reason', async () => {
    show({ runs: [run({ state: 'failed', error: 'Some pictures could not be put into the PDF' })] })
    expect(await screen.findByRole('alert')).toHaveTextContent('Some pictures could not be put into the PDF')
  })

  it('lists the exports newest first with up-to-date and draft markings, and opens them', async () => {
    vi.mocked(api.post).mockResolvedValue({ opened: 'x' })
    show({
      exports: [
        exportInfo({ name: '20261206-111500', dir: 'exports/20261206-111500', draft: true, up_to_date: false, files: { pdf: 'exports/20261206-111500/book.pdf' } }),
        exportInfo({}),
      ],
    })
    const list = await screen.findByRole('list', { name: 'Exports' })
    const items = within(list).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(items[0]).toHaveTextContent('Draft')
    expect(items[0]).toHaveTextContent('Out of date')
    expect(items[1]).toHaveTextContent('Up to date')
    expect(items[1]).not.toHaveTextContent('Draft')

    await userEvent.click(within(items[1]).getByRole('button', { name: 'Open the PDF' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/open-path', { path: 'exports/20261206-101500/book.pdf' })
    await userEvent.click(within(items[1]).getByRole('button', { name: 'Show in folder' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/open-path', { path: 'exports/20261206-101500' })
  })

  it('says when the computer has nothing to open a file with', async () => {
    vi.mocked(api.post).mockRejectedValue(new ApiError(409, 'This computer has no program to open that with.', { code: 'cannot_open' }))
    show({ exports: [exportInfo({})] })
    const list = await screen.findByRole('list', { name: 'Exports' })
    await userEvent.click(within(list).getByRole('button', { name: 'Open the PDF' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('no program to open')
  })

  it('a read-only book cannot export but can still open what is there and see the checks', async () => {
    show({ readOnly: true, issues: [soft], exports: [exportInfo({})] })
    expect(await screen.findByRole('button', { name: 'Export the book' })).toBeDisabled()
    expect(screen.getByRole('checkbox', { name: /Draft/ })).toBeDisabled()
    for (const button of screen.getAllByRole('button', { name: 'Open the PDF' })) expect(button).toBeEnabled()
    expect(screen.getByText(/open read-only/i)).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'Warnings' })).toBeInTheDocument()
  })

  it('shows what is wrong when the checks cannot be read', async () => {
    vi.mocked(api.get).mockRejectedValue(new ApiError(400, 'The plan is broken'))
    render(Export, { bookId: 'moon-rabbit', book: book(), runs: [], onbook: vi.fn() })
    expect(await screen.findByRole('alert')).toHaveTextContent('The plan is broken')
  })

  it('looks again when an export finishes', async () => {
    serve({ exports: [] })
    const { rerender } = render(Export, { bookId: 'moon-rabbit', book: book(), runs: [run({})], onbook: vi.fn() })
    await screen.findByRole('progressbar', { name: 'Export progress' })
    serve({ exports: [exportInfo({})] })
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run({ state: 'complete', done: 3 })], onbook: vi.fn() })
    expect(await screen.findByRole('list', { name: 'Exports' })).toBeInTheDocument()
  })

  it('shows Your PDF is ready under the button after export', async () => {
    serve({ exports: [] })
    const { rerender } = render(Export, { bookId: 'moon-rabbit', book: book(), runs: [run({})], onbook: vi.fn() })
    const footer = await screen.findByRole('region', { name: 'Make the PDF' })
    expect(within(footer).getByRole('progressbar', { name: 'Export progress' })).toBeInTheDocument()
    serve({ exports: [exportInfo({})] })
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run({ state: 'complete', done: 3 })], onbook: vi.fn() })
    const ready = await within(footer).findByText('Your PDF is ready')
    expect(ready.closest('[aria-live]')).toHaveAttribute('aria-live', 'polite')
    vi.mocked(api.post).mockResolvedValue({ opened: 'x' })
    await userEvent.click(within(footer).getByRole('button', { name: 'Open the PDF' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/open-path', { path: 'exports/20261206-101500/book.pdf' })
    await userEvent.click(within(footer).getByRole('button', { name: 'Show in folder' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/open-path', { path: 'exports/20261206-101500' })
    // the primary button is right above it, in the same footer
    expect(within(footer).getByRole('button', { name: 'Export the book' })).toHaveClass('primary')
  })

  it('says when the last PDF no longer matches the book', async () => {
    show({ exports: [exportInfo({ up_to_date: false })] })
    const footer = await screen.findByRole('region', { name: 'Make the PDF' })
    expect(await within(footer).findByText(/Your last PDF is out of date/)).toBeInTheDocument()
    expect(within(footer).queryByText('Your PDF is ready')).not.toBeInTheDocument()
  })

  it('groups identical dpi warnings', async () => {
    const softOn = (n: number): CheckIssue => ({ ...soft, message: `Page ${n}: the picture is 512x512 px, about 120 dpi. It will print softer.`, target: `illustration/ill-${n}`, page_id: `page-${n}` })
    const font: CheckIssue = { ...soft, code: 'missing_glyph', message: 'The book font has no glyph for ☃ on page-2', step: 'layout', target: 'page/page-2' }
    show({ issues: [softOn(1), softOn(2), softOn(3), font] })
    const warnings = await screen.findByRole('group', { name: 'Warnings' })
    expect(within(warnings).getByText('3 pictures will print a little soft')).toBeInTheDocument()
    const details = warnings.querySelector('details')
    expect(details).not.toBeNull()
    expect(details).not.toHaveAttribute('open')
    expect(within(details as HTMLElement).getAllByRole('listitem')).toHaveLength(3)
    // nothing to do in another step about a soft picture: no link for them; the font note keeps its own
    expect(within(warnings).getAllByRole('link')).toHaveLength(1)
    expect(within(warnings).getByRole('link')).toHaveAccessibleName(/Layout/)
  })

  it('counts an export\'s warnings as the footer does, and accepted pictures apart, never as notes', async () => {
    show({ issues: [soft, accepted], exports: [exportInfo({ issues: [soft, soft, accepted] })] })
    const list = await screen.findByRole('list', { name: 'Exports' })
    expect(within(list).getByText('2 warnings')).toBeInTheDocument()
    expect(within(list).getByText('1 picture accepted as it is')).toBeInTheDocument()
    expect(list).not.toHaveTextContent(/note|problem/)
    const badge = within(await screen.findByRole('group', { name: 'Accepted as is and notes' })).getByText('Accepted as is')
    expect(badge).not.toHaveClass('done')
  })

  it('says nothing about warnings for an export that had none', async () => {
    show({ exports: [exportInfo({ issues: [] })] })
    const list = await screen.findByRole('list', { name: 'Exports' })
    expect(list).not.toHaveTextContent(/warning|accepted/)
  })

  it('keeps Export the book as the one primary when an up-to-date PDF exists', async () => {
    show({ exports: [exportInfo({ up_to_date: true })] })
    const footer = await screen.findByRole('region', { name: 'Make the PDF' })
    await within(footer).findByText('Your PDF is ready')
    const primaries = within(footer).getAllByRole('button').filter((b) => b.classList.contains('primary'))
    expect(primaries.map((b) => b.textContent)).toEqual(['Export the book'])
  })

  it('counts the warnings in the footer as warnings, the word the list heads them with', async () => {
    show({ issues: [soft, accepted] })
    const footer = await screen.findByRole('region', { name: 'Make the PDF' })
    await waitFor(() => expect(footer).toHaveTextContent('Ready to export, with 1 warning below.'))
  })

  it('keeps the newest checks when an older request answers last', async () => {
    let answerOld!: (v: ChecksView) => void
    const old = new Promise<ChecksView>((resolve) => (answerOld = resolve))
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path.endsWith('/exports')) return { exports: [] }
      return path.includes('draft=true') ? checks([staleImage], true) : old
    })
    render(Export, { bookId: 'moon-rabbit', book: book(), runs: [], onbook: vi.fn() })
    await userEvent.click(screen.getByRole('checkbox', { name: /Draft/ })) // a newer request, for a draft
    expect(await screen.findByRole('heading', { name: 'Checks for a draft' })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Export a draft' })).toBeEnabled())
    answerOld(checks([staleImage])) // the final-book checks, asked first, answer last
    await new Promise((r) => setTimeout(r, 20))
    expect(screen.getByRole('button', { name: 'Export a draft' })).toBeEnabled()
    expect(screen.queryByText(/must be fixed before the final export/)).not.toBeInTheDocument()
  })

  it('drops the error of an older check that fails after a newer one answered', async () => {
    let failOld!: (e: Error) => void
    const old = new Promise<ChecksView>((_, reject) => (failOld = reject))
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path.endsWith('/exports')) return { exports: [] }
      return path.includes('draft=true') ? checks([], true) : old
    })
    render(Export, { bookId: 'moon-rabbit', book: book(), runs: [], onbook: vi.fn() })
    await userEvent.click(screen.getByRole('checkbox', { name: /Draft/ }))
    expect(await screen.findByRole('heading', { name: 'Checks for a draft' })).toBeInTheDocument()
    failOld(new Error('too late'))
    await new Promise((r) => setTimeout(r, 20))
    expect(screen.queryByText('too late')).not.toBeInTheDocument()
  })
})
