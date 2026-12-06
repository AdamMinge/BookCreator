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
    await userEvent.click(await screen.findByRole('button', { name: 'Open the PDF' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('no program to open')
  })

  it('a read-only book cannot export but can still open what is there and see the checks', async () => {
    show({ readOnly: true, issues: [soft], exports: [exportInfo({})] })
    expect(await screen.findByRole('button', { name: 'Export the book' })).toBeDisabled()
    expect(screen.getByRole('checkbox', { name: /Draft/ })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Open the PDF' })).toBeEnabled()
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
})
