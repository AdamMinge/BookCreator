import { render, screen, waitFor, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { choose } from '../lib/testing/select'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn() },
}))

import { api, ApiError } from '../lib/api'
import PresetEditor from './PresetEditor.svelte'

const REVISION = '0123456789abcdef0123456789abcdef01234567'

const style = (id: string, over: Record<string, unknown> = {}) => ({
  id,
  name: id === 'storybook' ? 'Classic storybook' : `Style ${id}`,
  description: 'Warm gouache.',
  prompt: 'Warm gouache pictures',
  avoid: 'photorealism',
  palette: ['#d9a066', '#8fae7e'],
  sample: null,
  sample_url: null,
  local: {},
  openai_prompt: '',
  version: 1,
  builtin: true,
  user: false,
  ...over,
})

const format = (id: string, over: Record<string, unknown> = {}) => ({
  id,
  name: id === 'a4-comic' ? 'A4 comic' : `Format ${id}`,
  description: 'Pages.',
  kind: 'picture_book',
  page_sizes: { A4: [210, 297], '21x21': [210, 210] },
  default_page_size: 'A4',
  bleed_mm: 3,
  safe_margin_mm: 10,
  templates: ['image_above_text', 'spread'],
  typography: { font: 'serif', body_pt: 16, min_pt: 11, line_height: 1.35 },
  comic: null,
  front_matter: { cover: true, title_page: true, dedication: false, end_page: false, back_cover: false },
  version: 1,
  builtin: true,
  user: false,
  ...over,
})

let listing: { styles: ReturnType<typeof style>[]; formats: ReturnType<typeof format>[] }

beforeEach(() => {
  vi.resetAllMocks()
  listing = {
    styles: [style('storybook'), style('mine', { name: 'My style', builtin: false, user: true })],
    formats: [
      format('a4-comic', { kind: 'comic', templates: ['comic_1', 'comic_2'], comic: { panels_min: 1, panels_max: 4, gutter_mm: 4, reading: 'ltr' } }),
      format('my-format', { name: 'My format', builtin: false, user: true }),
    ],
  }
  vi.mocked(api.get).mockImplementation(async () => structuredClone(listing))
})

async function open(name: RegExp | string) {
  render(PresetEditor)
  const list = await screen.findByRole('list', { name: 'Presets' })
  await userEvent.click(within(list).getByRole('button', { name: name }))
}

describe('PresetEditor list', () => {
  it('lists formats and styles, and marks what is built in and what is the author’s', async () => {
    render(PresetEditor)
    const list = await screen.findByRole('list', { name: 'Presets' })
    expect(within(list).getByRole('button', { name: /Classic storybook/ })).toHaveTextContent('Built in')
    expect(within(list).getByRole('button', { name: /My style/ })).toHaveTextContent('Yours')
    expect(within(list).getByRole('button', { name: /A4 comic/ })).toBeInTheDocument()
    expect(within(list).getByRole('button', { name: /My format/ })).toBeInTheDocument()
  })

  it('opens the presets folder', async () => {
    vi.mocked(api.post).mockResolvedValue({ path: '/home/a/.config/bookcreator/presets' })
    render(PresetEditor)
    await userEvent.click(await screen.findByRole('button', { name: 'Open presets folder' }))
    expect(api.post).toHaveBeenCalledWith('/presets/open-folder')
  })
})

describe('built-in presets', () => {
  it('can be duplicated, not edited', async () => {
    await open(/Classic storybook/)
    expect(await screen.findByText('Built-in presets can be duplicated, not edited')).toBeInTheDocument()
    // plain text under its label, not disabled controls
    expect(screen.queryByRole('textbox', { name: 'Name' })).not.toBeInTheDocument()
    const name = screen.getByText('Name').closest('dl')!
    expect(within(name).getByText('Classic storybook')).toBeInTheDocument()
    expect(within(screen.getByText('Art style prompt').closest('dl')!).getByText('Warm gouache pictures')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save changes' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete' })).not.toBeInTheDocument()
  })

  it('shows a long value in full, as text that wraps', async () => {
    const avoid = 'photorealism, 3D render, harsh outlines, neon colours, lens flare, text in the picture, watermarks, signatures'
    listing.styles[0] = style('storybook', { avoid, palette: ['#7fb7e6', '#f6d38a', '#7dbb8b', '#e98f7a', '#2f3e5c', '#aabbcc'] })
    await open(/Classic storybook/)
    const term = (await screen.findByText('Avoid')).closest('dl')!
    expect(term.querySelector('dd')?.textContent).toBe(avoid)
    expect(term.querySelector('dd')).toHaveClass('plain')
    expect(within(screen.getByText('Palette').closest('dl')!).getByText(/#aabbcc$/)).toBeInTheDocument()
  })

  it('shows a built-in format as plain text too, with its page sizes listed', async () => {
    await open(/A4 comic/)
    expect(await screen.findByText('Built-in presets can be duplicated, not edited')).toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: 'Bleed (mm)' })).not.toBeInTheDocument()
    expect(within(screen.getByText('Bleed (mm)').closest('dl')!).getByText('3')).toBeInTheDocument()
    expect(within(screen.getByRole('list', { name: 'Page sizes' })).getByText('A4: 210 × 297 mm')).toBeInTheDocument()
  })

  it('Duplicate makes a copy and opens it for editing', async () => {
    vi.mocked(api.post).mockResolvedValue(style('storybook-copy', { name: 'Classic storybook copy', builtin: false, user: true }))
    await open(/Classic storybook/)
    await userEvent.click(await screen.findByRole('button', { name: 'Duplicate' }))
    expect(api.post).toHaveBeenCalledWith('/presets/style/storybook/duplicate')
    listing.styles.push(style('storybook-copy', { name: 'Classic storybook copy', builtin: false, user: true }))
    const name = await screen.findByRole('textbox', { name: 'Name' })
    await waitFor(() => expect(name).toBeEnabled())
    expect(name).toHaveValue('Classic storybook copy')
    expect(screen.queryByText('Built-in presets can be duplicated, not edited')).not.toBeInTheDocument()
  })
})

describe('editing a style', () => {
  it('saves the edited preset as it is, then says so', async () => {
    vi.mocked(api.put).mockResolvedValue({})
    await open(/My style/)
    const name = await screen.findByRole('textbox', { name: 'Name' })
    await userEvent.clear(name)
    await userEvent.type(name, 'Loose washes')
    const palette = screen.getByRole('textbox', { name: 'Palette' })
    await userEvent.clear(palette)
    await userEvent.type(palette, '#112233, #AABBCC')
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(api.put).toHaveBeenCalled())
    const [path, body] = vi.mocked(api.put).mock.calls[0] as [string, Record<string, unknown>]
    expect(path).toBe('/presets/style/mine')
    expect(body).toMatchObject({ id: 'mine', name: 'Loose washes', palette: ['#112233', '#AABBCC'], local: {} })
    expect(body).not.toHaveProperty('builtin')
    expect(body).not.toHaveProperty('user')
    expect(body).not.toHaveProperty('sample_url')
    expect(await screen.findByText('Saved.')).toBeInTheDocument()
  })

  it('shows a field error beside the field and sends nothing when a colour is not a colour', async () => {
    await open(/My style/)
    const palette = await screen.findByRole('textbox', { name: 'Palette' })
    await userEvent.clear(palette)
    await userEvent.type(palette, 'red, #123456')
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    expect(palette).toHaveAccessibleDescription(/not a colour/i)
    expect(api.put).not.toHaveBeenCalled()
  })

  it('needs a name', async () => {
    await open(/My style/)
    await userEvent.clear(await screen.findByRole('textbox', { name: 'Name' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    expect(screen.getByRole('textbox', { name: 'Name' })).toHaveAccessibleDescription(/give it a name/i)
    expect(api.put).not.toHaveBeenCalled()
  })

  it.each([
    ['LoRA revision', 'main', /40-character commit id/],
    ['LoRA file', 'style.bin', /\.safetensors/],
    ['LoRA repository', 'a/b/c', /owner\/name/],
    ['LoRA weight', 'heavy', /number/i],
  ])('checks %s like the local engine does', async (label, value, message) => {
    await open(/My style/)
    await userEvent.type(await screen.findByRole('textbox', { name: 'LoRA repository' }), 'someone/storybook-lora')
    await userEvent.type(screen.getByRole('textbox', { name: 'LoRA file' }), 'style.safetensors')
    await userEvent.type(screen.getByRole('textbox', { name: 'LoRA revision' }), REVISION)
    const field = screen.getByRole('textbox', { name: label })
    await userEvent.clear(field)
    await userEvent.type(field, value)
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    expect(field).toHaveAccessibleDescription(message)
    expect(api.put).not.toHaveBeenCalled()
  })

  it('saves a valid LoRA and leaves the unknown keys of `local` alone', async () => {
    listing.styles[1] = style('mine', { name: 'My style', builtin: false, user: true, local: { extra: 'kept' } })
    vi.mocked(api.put).mockResolvedValue({})
    await open(/My style/)
    await userEvent.type(await screen.findByRole('textbox', { name: 'LoRA repository' }), 'someone/storybook-lora')
    await userEvent.type(screen.getByRole('textbox', { name: 'LoRA file' }), 'style.safetensors')
    await userEvent.type(screen.getByRole('textbox', { name: 'LoRA revision' }), REVISION)
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(api.put).toHaveBeenCalled())
    const body = vi.mocked(api.put).mock.calls[0][1] as { local: Record<string, unknown> }
    expect(body.local).toMatchObject({ extra: 'kept', repo: 'someone/storybook-lora', file: 'style.safetensors', revision: REVISION })
  })

  it('shows what the server refused beside the field it is about', async () => {
    vi.mocked(api.put).mockRejectedValue(new ApiError(422, 'Some values are not valid.', { fields: { 'local.revision': 'The LoRA revision is not a commit' } }))
    await open(/My style/)
    await userEvent.type(await screen.findByRole('textbox', { name: 'LoRA repository' }), 'someone/storybook-lora')
    await userEvent.type(screen.getByRole('textbox', { name: 'LoRA file' }), 'style.safetensors')
    await userEvent.type(screen.getByRole('textbox', { name: 'LoRA revision' }), REVISION)
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'LoRA revision' })).toHaveAccessibleDescription(/not a commit/))
    expect(screen.queryByText('Saved.')).not.toBeInTheDocument()
  })

  it('shows a refused save that belongs to no field', async () => {
    vi.mocked(api.put).mockRejectedValue(new ApiError(500, 'Cannot save the preset: disk full'))
    await open(/My style/)
    await userEvent.click(await screen.findByRole('button', { name: 'Save changes' }))
    expect(await screen.findByText(/disk full/)).toBeInTheDocument()
  })
})

describe('editing a format', () => {
  it('saves the typography, templates and page sizes', async () => {
    vi.mocked(api.put).mockResolvedValue({})
    await open(/My format/)
    const body = await screen.findByRole('textbox', { name: 'Text size (pt)' })
    await userEvent.clear(body)
    await userEvent.type(body, '14')
    await userEvent.click(screen.getByRole('checkbox', { name: 'Image beside text' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(api.put).toHaveBeenCalled())
    const [path, sent] = vi.mocked(api.put).mock.calls[0] as [string, Record<string, any>]
    expect(path).toBe('/presets/format/my-format')
    expect(sent.typography).toEqual({ font: 'serif', body_pt: 14, min_pt: 11, line_height: 1.35 })
    expect(sent.templates).toEqual(['image_above_text', 'image_beside_text', 'spread'])
    expect(sent.page_sizes).toEqual({ A4: [210, 297], '21x21': [210, 210] })
    expect(sent.comic).toBeNull()
  })

  it('refuses a smallest text size above the text size', async () => {
    await open(/My format/)
    const min = await screen.findByRole('textbox', { name: 'Smallest text size (pt)' })
    await userEvent.clear(min)
    await userEvent.type(min, '20')
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    expect(min).toHaveAccessibleDescription(/larger than the text size/i)
    expect(api.put).not.toHaveBeenCalled()
  })

  it('needs at least one template and a default page size that exists', async () => {
    await open(/My format/)
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Image above text' }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Two-page spread' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    expect(screen.getByRole('group', { name: 'Page templates' })).toHaveAccessibleDescription(/at least one/i)
    expect(api.put).not.toHaveBeenCalled()
  })

  it('shows the comic settings only for a comic', async () => {
    await open(/My format/)
    await screen.findByRole('textbox', { name: 'Text size (pt)' })
    expect(screen.queryByRole('textbox', { name: 'Gutter (mm)' })).not.toBeInTheDocument()
    await choose(document.body, 'Kind', 'Comic')
    expect(await screen.findByRole('textbox', { name: 'Gutter (mm)' })).toBeInTheDocument()
  })
})

describe('deleting', () => {
  it('asks first, says books keep their copy, then deletes', async () => {
    vi.mocked(api.del).mockResolvedValue({ ok: true })
    await open(/My style/)
    await userEvent.click(await screen.findByRole('button', { name: 'Delete' }))
    const dialog = await screen.findByRole('dialog', { name: 'Delete “My style”?' })
    expect(within(dialog).getByText(/keep their own copy/)).toBeInTheDocument()
    expect(api.del).not.toHaveBeenCalled()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    expect(api.del).toHaveBeenCalledWith('/presets/style/mine')
  })

  it('keeps it when the author says so', async () => {
    await open(/My style/)
    await userEvent.click(await screen.findByRole('button', { name: 'Delete' }))
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Keep it' }))
    expect(api.del).not.toHaveBeenCalled()
  })
})
