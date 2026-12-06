// The preset editor's forms: what is typed (as text), the checks that mirror the server's
// (`bookcreator/presets/validate.py`, whose LoRA rules are the local engine's own), and the body
// that is saved. The server checks again; its answers are shown the same way, beside the field.
import type { Errors } from './validate'

export const COMIC_TEMPLATES = ['comic_1', 'comic_2', 'comic_3', 'comic_4']
export const PICTURE_BOOK_TEMPLATES = ['image_above_text', 'image_beside_text', 'full_page_caption', 'spread']

const COLOUR = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/
const LORA_REPO = /^[\w.-]+\/[\w.-]+$/
const LORA_REVISION = /^[0-9a-f]{40}$/

type Body = Record<string, unknown>

function number(text: string): number | null {
  const trimmed = text.trim().replace(',', '.')
  if (!/^-?\d+(\.\d+)?$/.test(trimmed)) return null
  return Number(trimmed)
}

// ------------------------------------------------------------------------------- styles

export interface StyleDraft {
  name: string
  description: string
  prompt: string
  avoid: string
  palette: string
  openai_prompt: string
  repo: string
  file: string
  revision: string
  weight: string
  trigger: string
}

export function toStyleDraft(preset: Body): StyleDraft {
  const local = (preset.local ?? {}) as Body
  const weight = local.weight
  return {
    name: String(preset.name ?? ''),
    description: String(preset.description ?? ''),
    prompt: String(preset.prompt ?? ''),
    avoid: String(preset.avoid ?? ''),
    palette: ((preset.palette ?? []) as string[]).join(', '),
    openai_prompt: String(preset.openai_prompt ?? ''),
    repo: String(local.repo ?? ''),
    file: String(local.file ?? ''),
    revision: String(local.revision ?? ''),
    weight: weight === undefined || weight === null ? '' : String(weight),
    trigger: String(local.trigger ?? ''),
  }
}

const colours = (text: string) => text.split(/[,\s]+/).filter(Boolean)

export function validateStyle(draft: StyleDraft): Errors {
  const errors: Errors = {}
  if (!draft.name.trim()) errors.name = 'Give it a name.'
  if (!draft.prompt.trim()) errors.prompt = 'Describe the look in a sentence or two: the pictures are made from it.'
  const bad = colours(draft.palette).find((c) => !COLOUR.test(c))
  if (bad) errors.palette = `${bad} is not a colour. Use colours like #d9a066.`
  const { repo, file, revision, weight, trigger } = draft
  if (!repo.trim()) {
    if (file.trim() || revision.trim() || trigger.trim()) {
      errors['local.repo'] = 'A LoRA needs its repository ("owner/name"). Fill it in, or clear the other LoRA fields.'
    }
    return errors
  }
  if (!LORA_REPO.test(repo.trim()) || repo.trim().split('/').some((p) => p === '.' || p === '..')) {
    errors['local.repo'] = `The LoRA repo "${repo.trim()}" is not a Hugging Face repo like "owner/name".`
  }
  const f = file.trim()
  if (!f.endsWith('.safetensors') || f.startsWith('/') || f.split('/').includes('..')) {
    errors['local.file'] = `The LoRA file "${f}" must be a .safetensors file in its repo (other formats can run code when loaded).`
  }
  if (!LORA_REVISION.test(revision.trim())) {
    errors['local.revision'] = 'The LoRA revision must be a full 40-character commit id, so the weights cannot change under a book.'
  }
  if (weight.trim() && number(weight) === null) {
    errors['local.weight'] = `The LoRA weight "${weight.trim()}" must be a number, such as 0.7.`
  }
  return errors
}

/** The preset as saved: the draft over the preset, keeping what the form does not show. */
export function buildStyle(preset: Body, draft: StyleDraft): Body {
  const { builtin: _b, user: _u, sample_url: _s, ...rest } = preset
  const local: Body = { ...((preset.local ?? {}) as Body) }
  for (const key of ['repo', 'file', 'revision', 'weight', 'trigger']) delete local[key]
  if (draft.repo.trim()) {
    local.repo = draft.repo.trim()
    local.file = draft.file.trim()
    local.revision = draft.revision.trim()
    const weight = number(draft.weight)
    if (weight !== null) local.weight = weight
    if (draft.trigger.trim()) local.trigger = draft.trigger.trim()
  }
  return {
    ...rest,
    name: draft.name.trim(),
    description: draft.description,
    prompt: draft.prompt,
    avoid: draft.avoid,
    palette: colours(draft.palette),
    openai_prompt: draft.openai_prompt,
    local,
  }
}

// ------------------------------------------------------------------------------- formats

export interface SizeDraft {
  name: string
  width: string
  height: string
}

export interface FormatDraft {
  name: string
  description: string
  kind: 'picture_book' | 'comic'
  sizes: SizeDraft[]
  defaultPageSize: string
  bleed: string
  safe: string
  templates: string[]
  font: string
  bodyPt: string
  minPt: string
  lineHeight: string
  panelsMin: string
  panelsMax: string
  gutter: string
  reading: 'ltr' | 'rtl'
  front: { cover: boolean; title_page: boolean; dedication: boolean; end_page: boolean; back_cover: boolean }
}

export function toFormatDraft(preset: Body): FormatDraft {
  const typography = (preset.typography ?? {}) as Body
  const comic = (preset.comic ?? {}) as Body
  const sizes = Object.entries((preset.page_sizes ?? {}) as Record<string, [number, number]>)
  const front = (preset.front_matter ?? {}) as Record<string, boolean>
  return {
    name: String(preset.name ?? ''),
    description: String(preset.description ?? ''),
    kind: preset.kind === 'comic' ? 'comic' : 'picture_book',
    sizes: sizes.map(([name, [w, h]]) => ({ name, width: String(w), height: String(h) })),
    defaultPageSize: String(preset.default_page_size ?? ''),
    bleed: String(preset.bleed_mm ?? 3),
    safe: String(preset.safe_margin_mm ?? 10),
    templates: [...((preset.templates ?? []) as string[])],
    font: String(typography.font ?? 'serif'),
    bodyPt: String(typography.body_pt ?? 16),
    minPt: String(typography.min_pt ?? 11),
    lineHeight: String(typography.line_height ?? 1.35),
    panelsMin: String(comic.panels_min ?? 1),
    panelsMax: String(comic.panels_max ?? 4),
    gutter: String(comic.gutter_mm ?? 4),
    reading: comic.reading === 'rtl' ? 'rtl' : 'ltr',
    front: {
      cover: front.cover ?? true,
      title_page: front.title_page ?? true,
      dedication: front.dedication ?? false,
      end_page: front.end_page ?? false,
      back_cover: front.back_cover ?? false,
    },
  }
}

export function validateFormat(draft: FormatDraft): Errors {
  const errors: Errors = {}
  if (!draft.name.trim()) errors.name = 'Give it a name.'
  const body = number(draft.bodyPt)
  const min = number(draft.minPt)
  const line = number(draft.lineHeight)
  if (body === null || body <= 0) errors['typography.body_pt'] = 'Enter the text size in points, more than 0.'
  if (min === null || min <= 0) errors['typography.min_pt'] = 'Enter the smallest text size in points, more than 0.'
  else if (body !== null && body > 0 && min > body) errors['typography.min_pt'] = 'The smallest text size is larger than the text size.'
  if (line === null || line <= 0) errors['typography.line_height'] = 'Enter the line height, more than 0 (1.3 is usual).'
  const bleed = number(draft.bleed)
  const safe = number(draft.safe)
  if (bleed === null || bleed < 0) errors.bleed_mm = 'Enter the bleed in millimetres, 0 or more.'
  if (safe === null || safe < 0) errors.safe_margin_mm = 'Enter the safe margin in millimetres, 0 or more.'
  const names = draft.sizes.map((s) => s.name.trim())
  if (draft.sizes.length === 0) errors.page_sizes = 'Add at least one page size.'
  else if (names.some((n) => !n)) errors.page_sizes = 'Every page size needs a name.'
  else if (new Set(names).size !== names.length) errors.page_sizes = 'Two page sizes have the same name.'
  else if (draft.sizes.some((s) => (number(s.width) ?? 0) < 50 || (number(s.height) ?? 0) < 50)) {
    errors.page_sizes = 'Page sizes are in millimetres, at least 50 each way.'
  }
  if (!errors.page_sizes && !names.includes(draft.defaultPageSize.trim())) {
    errors.default_page_size = 'Choose one of the page sizes above.'
  }
  if (draft.templates.length === 0) errors.templates = 'Choose at least one page template.'
  if (draft.kind === 'comic') {
    const least = number(draft.panelsMin)
    const most = number(draft.panelsMax)
    if (least === null || most === null || !(1 <= least && least <= most && most <= 4)) {
      errors['comic.panels_max'] = 'Panels per page go from 1 to 4, and the most cannot be fewer than the least.'
    }
    const gutter = number(draft.gutter)
    if (gutter === null || gutter < 0 || gutter > 30) errors['comic.gutter_mm'] = 'Enter the gap between panels in millimetres, 0 to 30.'
  }
  return errors
}

export function buildFormat(preset: Body, draft: FormatDraft): Body {
  const { builtin: _b, user: _u, ...rest } = preset
  const sizes: Record<string, [number, number]> = {}
  for (const s of draft.sizes) sizes[s.name.trim()] = [number(s.width) ?? 0, number(s.height) ?? 0]
  return {
    ...rest,
    name: draft.name.trim(),
    description: draft.description,
    kind: draft.kind,
    page_sizes: sizes,
    default_page_size: draft.defaultPageSize.trim(),
    bleed_mm: number(draft.bleed) ?? 0,
    safe_margin_mm: number(draft.safe) ?? 0,
    templates: draft.templates,
    typography: {
      font: draft.font,
      body_pt: number(draft.bodyPt) ?? 0,
      min_pt: number(draft.minPt) ?? 0,
      line_height: number(draft.lineHeight) ?? 0,
    },
    comic:
      draft.kind === 'comic'
        ? {
            panels_min: number(draft.panelsMin) ?? 1,
            panels_max: number(draft.panelsMax) ?? 4,
            gutter_mm: number(draft.gutter) ?? 0,
            reading: draft.reading,
          }
        : null,
    front_matter: { ...draft.front },
  }
}
