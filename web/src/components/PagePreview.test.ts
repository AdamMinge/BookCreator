import { fireEvent, render, screen, waitFor } from '@testing-library/svelte'
import { createRawSnippet } from 'svelte'
import { describe, expect, it, vi } from 'vitest'

vi.mock('../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn(), text: vi.fn() },
}))

import { api, ApiError } from '../lib/api'
import PagePreview from './PagePreview.svelte'

function later<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

const frame = () => screen.getByTitle('Preview of page 1') as HTMLIFrameElement

describe('PagePreview', () => {
  it('shows the page in a frame that may not run scripts', async () => {
    vi.mocked(api.text).mockResolvedValue('<p>one</p>')
    render(PagePreview, { bookId: 'a b', page: 3, version: 0, label: 'page 1' })
    await waitFor(() => expect(frame().srcdoc).toBe('<p>one</p>'))
    expect(api.text).toHaveBeenCalledWith('/books/a%20b/preview?page=3')
    expect(frame().getAttribute('sandbox')).toBe('allow-same-origin')
    expect(screen.queryByText('Updating preview…')).not.toBeInTheDocument()
  })

  it('dims the old preview and says so while the next one loads', async () => {
    const next = later<string>()
    vi.mocked(api.text).mockResolvedValueOnce('<p>one</p>').mockReturnValueOnce(next.promise)
    const { rerender } = render(PagePreview, { bookId: 'a', page: 3, version: 0, label: 'page 1' })
    await waitFor(() => expect(frame().srcdoc).toBe('<p>one</p>'))
    await rerender({ bookId: 'a', page: 3, version: 1, label: 'page 1' })
    expect(await screen.findByText('Updating preview…')).toBeInTheDocument()
    expect(frame().srcdoc).toBe('<p>one</p>') // the old one stays until the new one is there
    expect(frame().closest('.stage')).toHaveClass('dim')
    next.resolve('<p>two</p>')
    await waitFor(() => expect(frame().srcdoc).toBe('<p>two</p>'))
    expect(screen.queryByText('Updating preview…')).not.toBeInTheDocument()
  })

  it('ignores an answer that arrives after a newer one', async () => {
    const slow = later<string>()
    const fast = later<string>()
    vi.mocked(api.text).mockReturnValueOnce(slow.promise).mockReturnValueOnce(fast.promise)
    const { rerender } = render(PagePreview, { bookId: 'a', page: 3, version: 0, label: 'page 1' })
    await rerender({ bookId: 'a', page: 4, version: 0, label: 'page 1' })
    fast.resolve('<p>new</p>')
    await waitFor(() => expect(frame().srcdoc).toBe('<p>new</p>'))
    slow.resolve('<p>old</p>')
    await new Promise((r) => setTimeout(r, 20))
    expect(frame().srcdoc).toBe('<p>new</p>')
    expect(screen.queryByText('Updating preview…')).not.toBeInTheDocument()
  })

  it('says why the preview could not be made, and keeps the last one', async () => {
    vi.mocked(api.text).mockResolvedValueOnce('<p>one</p>').mockRejectedValueOnce(new ApiError(409, 'Plan the pages first'))
    const { rerender } = render(PagePreview, { bookId: 'a', page: 3, version: 0, label: 'page 1' })
    await waitFor(() => expect(frame().srcdoc).toBe('<p>one</p>'))
    await rerender({ bookId: 'a', page: 3, version: 1, label: 'page 1' })
    expect(await screen.findByRole('alert')).toHaveTextContent('Plan the pages first')
    expect(frame().srcdoc).toBe('<p>one</p>')
  })

  it('shows nothing to load without a page', () => {
    render(PagePreview, { bookId: 'a', page: null, version: 0, label: 'page 1' })
    expect(api.text).not.toHaveBeenCalled()
    expect(screen.getByText('Choose a page to preview.')).toBeInTheDocument()
  })

  it('sizes the frame to the page itself, though the pages sit in the middle of the wide measuring frame', async () => {
    vi.mocked(api.text).mockResolvedValue('<p>one</p>')
    render(PagePreview, { bookId: 'a', page: 3, version: 0, label: 'page 1' })
    await waitFor(() => expect(frame().srcdoc).toBe('<p>one</p>'))
    const rect = (left: number, top: number, width: number, height: number) =>
      ({ left, top, width, height, right: left + width, bottom: top + height, x: left, y: top, toJSON: () => ({}) }) as DOMRect
    const doc = new DOMParser().parseFromString('<section class="page"></section><section class="page"></section>', 'text/html')
    const [one, two] = [...doc.querySelectorAll<HTMLElement>('.page')]
    one.getBoundingClientRect = () => rect(1000, 30, 400, 600) // a spread, in the middle of 4000 px
    two.getBoundingClientRect = () => rect(1445, 30, 400, 600)
    Object.defineProperty(frame(), 'contentDocument', { value: doc, configurable: true })
    await fireEvent.load(frame())
    await waitFor(() => expect(frame().style.width).toBe('907px')) // 845 wide + 30 margin each side + 2, not 1845 + 30 + 2
    expect(frame().style.height).toBe('660px')
  })

  it('measures each page again in the wide frame: a spread after a single page, and no stale panels in between', async () => {
    const overlay = createRawSnippet<[string]>((id) => ({ render: () => `<span data-testid="over">${id()}</span>` }))
    vi.mocked(api.text).mockResolvedValueOnce('<p>single</p>').mockResolvedValueOnce('<p>spread</p>')
    const { rerender } = render(PagePreview, { bookId: 'a', page: 3, version: 0, label: 'page 1', panel: overlay })
    await waitFor(() => expect(frame().srcdoc).toBe('<p>single</p>'))
    const rect = (left: number, top: number, width: number, height: number) =>
      ({ left, top, width, height, right: left + width, bottom: top + height, x: left, y: top, toJSON: () => ({}) }) as DOMRect
    const wide = () => frame().style.width === '4000px'
    const load = async (pages: number) => {
      const markup = '<section class="page"></section>'.repeat(pages) + '<div class="panel" data-panel-id="panel-1"></div>'
      const doc = new DOMParser().parseFromString(markup, 'text/html')
      const found = [...doc.querySelectorAll<HTMLElement>('.page')]
      found.forEach((el, i) => {
        // only a frame as wide as the measuring frame keeps the pages side by side; a narrower one wraps them
        el.getBoundingClientRect = () => (wide() || i === 0 ? rect(30 + i * 445, 30, 400, 600) : rect(30, 700, 400, 600))
      })
      doc.querySelector<HTMLElement>('.panel')!.getBoundingClientRect = () => rect(40, 60, 100, 100)
      Object.defineProperty(frame(), 'contentDocument', { value: doc, configurable: true })
      await fireEvent.load(frame())
    }
    await load(1)
    await waitFor(() => expect(frame().style.width).toBe('462px'))
    expect(document.querySelectorAll('.layer')).toHaveLength(1)

    await rerender({ bookId: 'a', page: 4, version: 0, label: 'page 1', panel: overlay })
    await waitFor(() => expect(frame().srcdoc).toBe('<p>spread</p>'))
    // the new page is being measured: wide again, and the last page's panels are gone
    expect(frame().style.width).toBe('4000px')
    expect(document.querySelectorAll('.layer')).toHaveLength(0)
    await load(2)
    await waitFor(() => expect(frame().style.width).toBe('907px')) // two pages side by side, not one page and a stack
    expect(frame().style.height).toBe('660px')
  })

  describe('a reload of the same page', () => {
    const overlay = createRawSnippet<[string]>((id) => ({ render: () => `<span data-testid="over">${id()}</span>` }))
    const rect = (left: number, top: number, width: number, height: number) =>
      ({ left, top, width, height, right: left + width, bottom: top + height, x: left, y: top, toJSON: () => ({}) }) as DOMRect

    /** The frame's document: one page and the given panels, where the frame is not the wide one. */
    async function load(panelIds: string[]) {
      const markup = '<section class="page"></section>' + panelIds.map((id) => `<div class="panel" data-panel-id="${id}"></div>`).join('')
      const doc = new DOMParser().parseFromString(markup, 'text/html')
      doc.querySelector<HTMLElement>('.page')!.getBoundingClientRect = () => rect(30, 30, 400, 600)
      doc.querySelectorAll<HTMLElement>('.panel').forEach((el, i) => {
        el.getBoundingClientRect = () => rect(40, 40 + i * 150, 380, 140)
      })
      Object.defineProperty(frame(), 'contentDocument', { value: doc, configurable: true })
      await fireEvent.load(frame())
    }

    it('with identical HTML keeps the measured size and the panels (no load comes, so nothing is measured again)', async () => {
      vi.mocked(api.text).mockResolvedValue('<p>same</p>')
      const { rerender } = render(PagePreview, { bookId: 'a', page: 3, version: 0, label: 'page 1', panel: overlay })
      await waitFor(() => expect(frame().srcdoc).toBe('<p>same</p>'))
      await load(['panel-1'])
      await waitFor(() => expect(frame().style.width).toBe('462px'))
      await rerender({ bookId: 'a', page: 3, version: 1, label: 'page 1', panel: overlay })
      await waitFor(() => expect(api.text).toHaveBeenCalledTimes(2))
      await new Promise((r) => setTimeout(r, 30))
      expect(frame().style.width).toBe('462px') // not left at the 4000 px of the measuring frame
      expect(document.querySelectorAll('.layer')).toHaveLength(1)
    })

    it('back to the page it showed, before the other page answered, measures its panels again', async () => {
      const other = later<string>()
      vi.mocked(api.text).mockImplementation((path: string) => (path.endsWith('page=4') ? other.promise : Promise.resolve('<p>A</p>')))
      const { rerender } = render(PagePreview, { bookId: 'a', page: 3, version: 0, label: 'page 1', panel: overlay })
      await waitFor(() => expect(frame().srcdoc).toBe('<p>A</p>'))
      await load(['panel-1', 'panel-2'])
      await waitFor(() => expect(document.querySelectorAll('.layer')).toHaveLength(2))

      await rerender({ bookId: 'a', page: 4, version: 0, label: 'page 1', panel: overlay })
      expect(document.querySelectorAll('.layer')).toHaveLength(0) // another page: the layers are cleared
      await rerender({ bookId: 'a', page: 3, version: 0, label: 'page 1', panel: overlay })
      // the answer for page 3 is the HTML the frame already shows: no load comes, so its panels are measured here
      await waitFor(() => expect(document.querySelectorAll('.layer')).toHaveLength(2))
      expect(frame().style.width).toBe('462px')
      other.resolve('<p>B</p>') // the late answer for page 4 is ignored
      await new Promise((r) => setTimeout(r, 30))
      expect(frame().srcdoc).toBe('<p>A</p>')
      expect(document.querySelectorAll('.layer')).toHaveLength(2)
    })

    it('with changed HTML (a new template) is measured again and its panels replace the old ones', async () => {
      vi.mocked(api.text).mockResolvedValueOnce('<p>two panels</p>').mockResolvedValueOnce('<p>four panels</p>')
      const { rerender } = render(PagePreview, { bookId: 'a', page: 3, version: 0, label: 'page 1', panel: overlay })
      await waitFor(() => expect(frame().srcdoc).toBe('<p>two panels</p>'))
      await load(['panel-1', 'panel-2'])
      await waitFor(() => expect(document.querySelectorAll('.layer')).toHaveLength(2))
      await rerender({ bookId: 'a', page: 3, version: 1, label: 'page 1', panel: overlay })
      await waitFor(() => expect(frame().srcdoc).toBe('<p>four panels</p>'))
      expect(frame().style.width).toBe('4000px') // being measured
      await load(['panel-1', 'panel-2', 'panel-3', 'panel-4'])
      await waitFor(() => expect(frame().style.width).toBe('462px'))
      expect([...document.querySelectorAll('.layer')].map((l) => l.textContent)).toEqual(['panel-1', 'panel-2', 'panel-3', 'panel-4'])
    })
  })

  describe('over the panels of a comic page', () => {
    const overlay = createRawSnippet<[string]>((id) => ({ render: () => `<span data-testid="over">${id()}</span>` }))

    /** A frame whose document has two panels at known places, as a page of the preview does. */
    async function loaded(props: Record<string, unknown> = {}) {
      vi.mocked(api.text).mockResolvedValue('<p>one</p>')
      render(PagePreview, { bookId: 'a', page: 3, version: 0, label: 'page 1', panel: overlay, ...props })
      await waitFor(() => expect(frame().srcdoc).toBe('<p>one</p>'))
      const doc = new DOMParser().parseFromString(
        '<section class="page"></section><div class="panel" data-panel-id="panel-1-1"></div><div class="panel" data-panel-id="panel-1-2"></div><svg data-panel-id="panel-1-1"></svg>',
        'text/html',
      )
      const rect = (left: number, top: number, width: number, height: number) =>
        ({ left, top, width, height, right: left + width, bottom: top + height, x: left, y: top, toJSON: () => ({}) }) as DOMRect
      const boxes: Record<string, DOMRect> = { 'panel-1-1': rect(20, 40, 300, 200), 'panel-1-2': rect(20, 260, 300, 200) }
      doc.querySelectorAll<HTMLElement>('.panel').forEach((el) => {
        el.getBoundingClientRect = () => boxes[el.dataset.panelId!]
      })
      doc.querySelector<HTMLElement>('.page')!.getBoundingClientRect = () => rect(10, 10, 400, 600)
      Object.defineProperty(frame(), 'contentDocument', { value: doc, configurable: true })
      await fireEvent.load(frame())
    }

    it('puts what it is given over each panel, in the scale of the preview', async () => {
      await loaded()
      const layers = document.querySelectorAll<HTMLElement>('.layer')
      expect(layers).toHaveLength(2) // the bubbles svg with the same id is not a panel
      expect([...layers].map((l) => l.textContent)).toEqual(['panel-1-1', 'panel-1-2'])
      const scale = Number(/scale\(([\d.]+)\)/.exec(frame().style.transform)?.[1])
      expect(scale).toBeGreaterThan(0)
      expect(parseFloat(layers[0].style.left)).toBeCloseTo(20 * scale, 1)
      expect(parseFloat(layers[0].style.top)).toBeCloseTo(40 * scale, 1)
      expect(parseFloat(layers[0].style.width)).toBeCloseTo(300 * scale, 1)
      expect(parseFloat(layers[1].style.top)).toBeCloseTo(260 * scale, 1)
    })

    it('measures the panels once the frame has its final width, because the pages sit in the middle of it', async () => {
      vi.mocked(api.text).mockResolvedValue('<p>one</p>')
      render(PagePreview, { bookId: 'a', page: 3, version: 0, label: 'page 1', panel: overlay })
      await waitFor(() => expect(frame().srcdoc).toBe('<p>one</p>'))
      const rect = (left: number, top: number, width: number, height: number) =>
        ({ left, top, width, height, right: left + width, bottom: top + height, x: left, y: top, toJSON: () => ({}) }) as DOMRect
      const doc = new DOMParser().parseFromString('<section class="page"></section><div class="panel" data-panel-id="panel-1-1"></div>', 'text/html')
      // while the frame is as wide as the measuring frame the page is centred far to the right
      const shifted = () => (frame().style.width === '4000px' ? 1900 : 0)
      doc.querySelector<HTMLElement>('.page')!.getBoundingClientRect = () => rect(shifted() + 10, 10, 400, 600)
      doc.querySelector<HTMLElement>('.panel')!.getBoundingClientRect = () => rect(shifted() + 20, 40, 300, 200)
      Object.defineProperty(frame(), 'contentDocument', { value: doc, configurable: true })
      await fireEvent.load(frame())
      const layer = await waitFor(() => {
        const found = document.querySelector<HTMLElement>('.layer')
        expect(found).not.toBeNull()
        return found!
      })
      const scale = Number(/scale\(([\d.]+)\)/.exec(frame().style.transform)?.[1])
      expect(parseFloat(layer.style.left)).toBeCloseTo(20 * scale, 1) // not (1900 + 20) * scale
    })

    it('draws nothing over the page when it is not given anything to draw', async () => {
      await loaded({ panel: undefined })
      expect(document.querySelectorAll('.layer')).toHaveLength(0)
    })
  })
})
