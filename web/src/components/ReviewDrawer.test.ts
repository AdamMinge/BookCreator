import { render, screen, waitFor, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn() },
}))

import { api } from '../lib/api'
import { pick } from '../lib/testing/select'
import type { Character, CandidateList, IllustrationInfo } from '../lib/types'
import { makePayload } from '../test-fixtures'
import ReviewDrawer from './ReviewDrawer.svelte'

function ill(id: string, name: string, over: Partial<IllustrationInfo> = {}): IllustrationInfo {
  return {
    id,
    kind: 'scene',
    name,
    description: `${name} scene`,
    cast: [],
    aspect_ratio: 1,
    status: 'missing',
    stale_reason: null,
    selected: null,
    candidate_count: 0,
    stale_candidates: 0,
    pilot: false,
    text: '',
    ...over,
  }
}

const picked = (id: string) => ({ id, path: `images/${id}.png`, created_at: '2026-12-06T10:00:00', provider: 'fake', model: 'fake' })

function list(target: string, ids: string[], selected: string | null): CandidateList {
  return {
    target,
    selected,
    candidates: ids.map((id) => ({ id, path: `images/${id}.png`, created_at: '2026-12-06T10:00:00', provider: 'fake', model: 'fake', stale: false })),
  }
}

const items = [
  ill('ill-1', 'Page 1', { candidate_count: 3, text: 'Max finds a kite.' }),
  ill('ill-2', 'Page 2', { status: 'fresh', selected: picked('p2'), candidate_count: 1, text: 'They run up the hill.' }),
  ill('ill-3', 'Page 3', { status: 'fresh', selected: picked('p3'), candidate_count: 2 }),
  ill('ill-4', 'Page 4', { candidate_count: 2, text: 'The kite flies to the moon.' }),
]

const max: Character = {
  id: 'max',
  name: 'Max',
  kind: 'human',
  role: '',
  description: '',
  personality: '',
  outfits: { everyday: 'a jumper', pyjamas: 'striped pyjamas' },
  default_outfit: 'everyday',
  photos: [],
  use_photos_with_openai: false,
  looks: '',
  animal_body: 'real' as const,
}
// the first picture has Max in it: its dropdown of outfits is in the drawer
const withMax = [ill('ill-1', 'Page 1', { candidate_count: 3, cast: [{ character_id: 'max', outfit: 'everyday' }] }), ...items.slice(1)]

function show(openId = 'ill-1', shownItems: IllustrationInfo[] = items, characters: Character[] = []) {
  const lists: Record<string, CandidateList> = {
    'illustration/ill-1': list('illustration/ill-1', ['a', 'b', 'c'], null),
    'illustration/ill-2': list('illustration/ill-2', ['p2'], 'p2'),
    'illustration/ill-3': list('illustration/ill-3', ['p3', 'q3'], 'p3'),
    'illustration/ill-4': list('illustration/ill-4', ['d', 'e'], null),
    'illustration/s-1': list('illustration/s-1', ['s1a', 's1b'], 's1a'),
    'illustration/s-2': list('illustration/s-2', ['s2a', 's2b'], 's2a'),
    'illustration/s-3': list('illustration/s-3', ['s3a', 's3b'], 's3a'),
  }
  vi.mocked(api.get).mockImplementation(async (path: string) => {
    const target = decodeURIComponent(path.split('target=')[1] ?? '')
    return lists[target]
  })
  vi.mocked(api.post).mockImplementation(async (_path: string, body: unknown) => {
    const { target, candidate_id } = body as { target: string; candidate_id: string }
    lists[target] = { ...lists[target], selected: candidate_id }
    return makePayload()
  })
  const onclose = vi.fn()
  const onchanged = vi.fn()
  const result = render(ReviewDrawer, {
    bookId: 'moon-rabbit',
    items: shownItems,
    openId,
    characters,
    readOnly: false,
    runs: [],
    onbook: vi.fn(),
    onview: vi.fn(),
    onchanged,
    onmore: vi.fn(),
    onclose,
  })
  return { onclose, onchanged, ...result }
}

const shown = (name: string) => within(screen.getByRole('dialog', { name: 'Review pictures' })).findByRole('region', { name: `${name} in detail` })

beforeEach(() => {
  vi.resetAllMocks()
})

describe('ReviewDrawer', () => {
  it('arrow keys move, 2 chooses version 2, Enter chooses and moves to the next needing a choice', async () => {
    const { onchanged } = show()
    const drawer = screen.getByRole('dialog', { name: 'Review pictures' })
    await shown('Page 1')
    expect(within(drawer).getByText('Max finds a kite.')).toBeInTheDocument() // the page text
    expect(within(drawer).getByText('1 of 4')).toBeInTheDocument()
    await within(drawer).findByRole('button', { name: 'Choose version 3' })

    await userEvent.keyboard('{ArrowRight}')
    await shown('Page 2')
    expect(within(drawer).getByText('They run up the hill.')).toBeInTheDocument()
    await userEvent.keyboard('{ArrowLeft}')
    await shown('Page 1')
    await within(drawer).findByRole('button', { name: 'Choose version 3' })

    await userEvent.keyboard('2')
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/select', { target: 'illustration/ill-1', candidate_id: 'b' })
    await waitFor(() => expect(within(drawer).getByRole('button', { name: 'Choose version 2' })).toHaveAttribute('aria-pressed', 'true'))
    expect(onchanged).toHaveBeenCalled()

    await userEvent.keyboard('{Enter}')
    await shown('Page 4') // pages 2 and 3 already have a picture chosen
    expect(api.post).toHaveBeenCalledTimes(1) // version 2 was chosen already: nothing sent twice
    expect(within(drawer).getByText('The kite flies to the moon.')).toBeInTheDocument()
  })

  it('Choose & next chooses the version picked with the keys, and says when nothing is left', async () => {
    show('ill-4')
    const drawer = screen.getByRole('dialog', { name: 'Review pictures' })
    await within(drawer).findByRole('button', { name: 'Choose version 2' })
    await userEvent.keyboard('2')
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/select', { target: 'illustration/ill-4', candidate_id: 'e' }))
    await userEvent.click(within(drawer).getByRole('button', { name: 'Choose & next' }))
    await shown('Page 1') // round to the start: page 1 still needs a choice
    await within(drawer).findByRole('button', { name: 'Choose version 1' })
    await userEvent.click(within(drawer).getByRole('button', { name: 'Choose version 1' }))
    await userEvent.click(within(drawer).getByRole('button', { name: 'Choose & next' }))
    expect(await within(drawer).findByText('Every picture has a version chosen.')).toBeInTheDocument()
  })

  it('does not take the keys while the scene description is being typed', async () => {
    show()
    const drawer = screen.getByRole('dialog', { name: 'Review pictures' })
    const box = await within(drawer).findByRole('textbox', { name: 'Scene description' })
    await within(drawer).findByRole('button', { name: 'Choose version 3' })
    await userEvent.type(box, '2{ArrowRight}')
    expect(api.post).not.toHaveBeenCalled()
    expect(within(drawer).getByRole('region', { name: 'Page 1 in detail' })).toBeInTheDocument()
  })

  it('keys pressed in a comparison do not move the review behind it', async () => {
    show()
    const drawer = screen.getByRole('dialog', { name: 'Review pictures' })
    await shown('Page 1')
    await within(drawer).findByRole('button', { name: 'Choose version 3' })
    await userEvent.click(within(drawer).getByRole('button', { name: 'Compare…' }))
    const marks = within(drawer).getAllByRole('checkbox', { name: 'Compare' })
    await userEvent.click(marks[0])
    await userEvent.click(marks[1])
    await userEvent.click(within(drawer).getByRole('button', { name: 'Compare 2 side by side' }))
    const compare = screen.getByRole('dialog', { name: 'Compare pictures' })
    for (const key of ['{ArrowRight}', '{ArrowRight}', '2', '{Enter}']) await userEvent.keyboard(key)
    expect(within(drawer).getByText('1 of 4')).toBeInTheDocument() // still on page 1
    expect(api.post).not.toHaveBeenCalled() // and nothing was chosen
    await userEvent.keyboard('{Escape}') // closes the comparison only, not the review
    expect(screen.queryByRole('dialog', { name: 'Compare pictures' })).not.toBeInTheDocument()
    expect(compare).not.toBeInTheDocument()
    expect(screen.getByRole('dialog', { name: 'Review pictures' })).toBeInTheDocument()
  })

  it('Escape closes it', async () => {
    const { onclose } = show()
    await shown('Page 1')
    await userEvent.keyboard('{Escape}')
    expect(onclose).toHaveBeenCalled()
  })

  it('a dropdown inside it takes Escape first: the list closes, the drawer stays; the next Escape closes the drawer', async () => {
    const { onclose } = show('ill-1', withMax, [max])
    const outfit = await screen.findByRole('combobox', { name: 'Outfit of Max' })
    outfit.focus()
    await userEvent.keyboard('{Enter}')
    expect(screen.getByRole('listbox')).toBeVisible()
    await userEvent.keyboard('{ArrowDown}')
    await userEvent.keyboard('{ArrowRight}2') // keys of the list, not of the drawer: no picture is chosen
    expect(api.post).not.toHaveBeenCalled()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(onclose).not.toHaveBeenCalled()
    expect(outfit).toHaveFocus()
    await userEvent.keyboard('{Escape}')
    expect(onclose).toHaveBeenCalledOnce()
  })

  it('a dropdown inside it can be chosen from', async () => {
    vi.mocked(api.put).mockResolvedValue(makePayload())
    show('ill-1', withMax, [max])
    const drawer = screen.getByRole('dialog', { name: 'Review pictures' })
    const outfit = await within(drawer).findByRole('combobox', { name: 'Outfit of Max' })
    await pick(outfit, 'pyjamas')
    expect(outfit).toHaveTextContent('pyjamas')
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(drawer.contains(document.activeElement)).toBe(true)
  })

  it('keeps its keys when the picture changes under a focused version button', async () => {
    const { onclose } = show()
    const drawer = screen.getByRole('dialog', { name: 'Review pictures' })
    await userEvent.click(await within(drawer).findByRole('button', { name: 'Choose version 2' }))
    await waitFor(() => expect(within(drawer).getByRole('button', { name: 'Choose version 2' })).toHaveAttribute('aria-pressed', 'true'))
    await userEvent.keyboard('{ArrowRight}')
    await shown('Page 2')
    expect(drawer.contains(document.activeElement)).toBe(true)
    await userEvent.keyboard('{Escape}')
    expect(onclose).toHaveBeenCalled()
  })

  it('keeps Tab inside the drawer', async () => {
    show()
    const drawer = screen.getByRole('dialog', { name: 'Review pictures' })
    await within(drawer).findByRole('button', { name: 'Choose version 3' })
    for (let i = 0; i < 40; i++) {
      await userEvent.tab()
      expect(drawer.contains(document.activeElement)).toBe(true)
    }
    for (let i = 0; i < 5; i++) {
      await userEvent.tab({ shift: true })
      expect(drawer.contains(document.activeElement)).toBe(true)
    }
  })

  it('gives the focus back to what opened it', async () => {
    const opener = document.createElement('button')
    opener.textContent = 'Open Page 1'
    document.body.append(opener)
    opener.focus()
    const { unmount } = show()
    await shown('Page 1')
    expect(document.activeElement).not.toBe(opener)
    unmount()
    expect(document.activeElement).toBe(opener)
    opener.remove()
  })

  it('Enter moves past out-of-date pictures without counting them as dealt with', async () => {
    const stale = (id: string, name: string, chosen: string) =>
      ill(id, name, { status: 'stale', selected: picked(chosen), candidate_count: 2, stale_reason: 'The look of Max changed after this picture was made.' })
    show('s-1', [stale('s-1', 'Stale 1', 's1a'), stale('s-2', 'Stale 2', 's2a'), stale('s-3', 'Stale 3', 's3a')])
    const drawer = screen.getByRole('dialog', { name: 'Review pictures' })
    await shown('Stale 1')
    await userEvent.keyboard('{Enter}')
    await shown('Stale 2')
    await userEvent.keyboard('{Enter}')
    await shown('Stale 3')
    await userEvent.keyboard('{Enter}')
    await shown('Stale 1') // round again: none of them was dealt with
    expect(within(drawer).queryByText('Every picture has a version chosen.')).not.toBeInTheDocument()
    expect(api.post).not.toHaveBeenCalled()
  })

  it('a choice that answers after moving on counts for its own picture', async () => {
    show()
    const drawer = screen.getByRole('dialog', { name: 'Review pictures' })
    await within(drawer).findByRole('button', { name: 'Choose version 3' })
    let answer!: () => void
    vi.mocked(api.post).mockImplementationOnce(() => new Promise((resolve) => (answer = () => resolve(makePayload()))))
    await userEvent.keyboard('2') // page 1, version 2: on its way
    await userEvent.keyboard('{ArrowRight}')
    await shown('Page 2')
    answer()
    await new Promise((r) => setTimeout(r, 20))
    await userEvent.keyboard('{Enter}')
    await shown('Page 4')
    await userEvent.click(await within(drawer).findByRole('button', { name: 'Choose version 1' }))
    await userEvent.click(within(drawer).getByRole('button', { name: 'Choose & next' }))
    // page 1 got its version (late): nothing is left, and page 2 was never touched
    expect(await within(drawer).findByText('Every picture has a version chosen.')).toBeInTheDocument()
  })
})
