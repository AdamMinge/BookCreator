// The book settings form: spec <-> text fields, validation and the spec to send.
// A field that is not valid keeps its text in the form but the saved value is sent instead.

import type { BookSpec, SettingsPatch } from './types'
import { POSITIVE_NUMBER, WHOLE_NUMBER, positiveNumber, wholeNumber, type Errors } from './validate'

export interface BookDraft {
  title: string
  language: string
  audience: string
  genre: string
  ageMin: string
  ageMax: string
  contentPages: string
  dedication: string
  endText: string
  pageSize: string
  font: string
  bodyPt: string
  minPt: string
  lineHeight: string
  textProvider: string
  textModel: string
  imageProvider: string
  openaiModel: string
  openaiQuality: string
  localEngine: string
  localQuality: string
  localSteps: string
  localSize: string
  localRefSize: string
  designVersions: string
  illustrationVersions: string
  pilotCount: string
  maxRequests: string
}

export function toDraft(spec: BookSpec): BookDraft {
  const g = spec.generation
  const t = spec.format.typography
  return {
    title: spec.title,
    language: spec.language,
    audience: spec.audience,
    genre: spec.story.genre ?? '',
    ageMin: spec.age_range ? String(spec.age_range[0]) : '',
    ageMax: spec.age_range ? String(spec.age_range[1]) : '',
    contentPages: String(spec.content_pages),
    dedication: spec.dedication,
    endText: spec.end_text,
    pageSize: spec.page_size,
    font: t.font,
    bodyPt: String(t.body_pt),
    minPt: String(t.min_pt),
    lineHeight: String(t.line_height),
    textProvider: g.text_provider,
    textModel: g.text_model ?? '',
    imageProvider: g.image_provider,
    openaiModel: g.openai_model,
    openaiQuality: g.openai_quality,
    localEngine: g.local_engine,
    localQuality: g.local_quality ?? 'balanced',
    localSteps: String(g.local_steps ?? 4),
    localSize: String(g.local_size ?? 1024),
    localRefSize: String(g.local_ref_size ?? 512),
    designVersions: String(g.design_versions),
    illustrationVersions: String(g.illustration_versions),
    pilotCount: String(g.pilot_count),
    maxRequests: String(g.max_requests_per_run),
  }
}

/** Errors by the same dotted keys the server uses for its own field errors. */
export function validateDraft(d: BookDraft, spec: BookSpec): Errors {
  const errors: Errors = {}
  if (!d.title.trim()) errors.title = 'Give your book a title.'
  else if (d.title.trim().length > 200) errors.title = 'Keep the title under 200 characters.'
  if (!d.language.trim()) errors.language = 'Choose a language.'
  if (wholeNumber(d.contentPages) === null) errors.content_pages = WHOLE_NUMBER

  const hasMin = d.ageMin.trim() !== ''
  const hasMax = d.ageMax.trim() !== ''
  if (hasMin || hasMax) {
    const min = wholeNumber(d.ageMin, 0)
    const max = wholeNumber(d.ageMax, 0)
    if (min === null || max === null) errors.age_range = 'Enter both ages as whole numbers, or leave both empty.'
    else if (min > max) errors.age_range = 'The first age must not be higher than the second.'
  }

  if (!(d.pageSize in spec.format.page_sizes)) errors.page_size = 'Choose one of the sizes listed.'

  const body = positiveNumber(d.bodyPt)
  const min = positiveNumber(d.minPt)
  if (body === null) errors['format.typography.body_pt'] = POSITIVE_NUMBER
  if (min === null) errors['format.typography.min_pt'] = POSITIVE_NUMBER
  else if (body !== null && min > body) {
    errors['format.typography.min_pt'] = 'The smallest size cannot be bigger than the normal size.'
  }
  if (positiveNumber(d.lineHeight) === null) errors['format.typography.line_height'] = POSITIVE_NUMBER

  if (!d.textProvider.trim()) errors['generation.text_provider'] = 'Choose a text provider.'
  if (!d.openaiModel.trim()) errors['generation.openai_model'] = 'Enter the OpenAI image model name.'
  const counts: [string, string][] = [
    ['generation.design_versions', d.designVersions],
    ['generation.illustration_versions', d.illustrationVersions],
    ['generation.pilot_count', d.pilotCount],
    ['generation.max_requests_per_run', d.maxRequests],
  ]
  for (const [key, text] of counts) if (wholeNumber(text) === null) errors[key] = WHOLE_NUMBER
  if (d.localQuality === 'custom') {
    const steps = wholeNumber(d.localSteps)
    if (steps === null || steps > 16) errors['generation.local_steps'] = 'Enter 1 to 16 steps.'
    for (const [key, text, min, max] of [
      ['generation.local_size', d.localSize, 512, 1536],
      ['generation.local_ref_size', d.localRefSize, 256, 768],
    ] as const) {
      const n = wholeNumber(text)
      if (n === null || n < min || n > max || n % 64 !== 0) errors[key] = `Enter a multiple of 64 from ${min} to ${max}.`
    }
  }
  return errors
}

/** `base` with the draft's valid fields applied. Fields with an error keep their saved value. */
export function buildSpec(base: BookSpec, d: BookDraft, errors: Errors): BookSpec {
  const spec: BookSpec = JSON.parse(JSON.stringify(base)) // base may be reactive state
  const ok = (key: string) => !(key in errors)
  const num = (text: string) => Number(text.trim().replace(',', '.'))

  if (ok('title')) spec.title = d.title.trim()
  if (ok('language')) spec.language = d.language.trim()
  spec.audience = d.audience
  spec.story.genre = d.genre.trim()
  if (ok('age_range')) {
    spec.age_range = d.ageMin.trim() === '' && d.ageMax.trim() === '' ? null : [num(d.ageMin), num(d.ageMax)]
  }
  if (ok('content_pages')) spec.content_pages = num(d.contentPages)
  spec.dedication = d.dedication
  spec.end_text = d.endText
  if (ok('page_size')) spec.page_size = d.pageSize

  const t = spec.format.typography
  t.font = d.font as typeof t.font
  if (ok('format.typography.body_pt')) t.body_pt = num(d.bodyPt)
  if (ok('format.typography.min_pt')) t.min_pt = num(d.minPt)
  if (ok('format.typography.line_height')) t.line_height = num(d.lineHeight)

  const g = spec.generation
  if (ok('generation.text_provider')) g.text_provider = d.textProvider.trim()
  g.text_model = d.textModel.trim() || null
  g.image_provider = d.imageProvider as typeof g.image_provider
  if (ok('generation.openai_model')) g.openai_model = d.openaiModel.trim()
  g.openai_quality = d.openaiQuality as typeof g.openai_quality
  g.local_engine = d.localEngine
  g.local_quality = d.localQuality as typeof g.local_quality
  if (ok('generation.local_steps')) g.local_steps = num(d.localSteps)
  if (ok('generation.local_size')) g.local_size = num(d.localSize)
  if (ok('generation.local_ref_size')) g.local_ref_size = num(d.localRefSize)
  if (ok('generation.design_versions')) g.design_versions = num(d.designVersions)
  if (ok('generation.illustration_versions')) g.illustration_versions = num(d.illustrationVersions)
  if (ok('generation.pilot_count')) g.pilot_count = num(d.pilotCount)
  if (ok('generation.max_requests_per_run')) g.max_requests_per_run = num(d.maxRequests)
  return spec
}

const SCALAR_SETTINGS = [
  'title',
  'language',
  'audience',
  'age_range',
  'content_pages',
  'page_size',
  'dedication',
  'end_text',
] as const

/** What differs between the saved spec and the spec built from the form: the body of
 * PUT /settings. Only changed settings are sent, so the server never has to be told about (and
 * can never be made to overwrite) a character, a place, the style, or a setting this form did
 * not touch. Empty when nothing changed. */
export function settingsPatch(saved: BookSpec, next: BookSpec): SettingsPatch {
  const differs = (a: unknown, b: unknown) => JSON.stringify(a) !== JSON.stringify(b)
  const patch: Record<string, unknown> = {}
  for (const key of SCALAR_SETTINGS) if (differs(saved[key], next[key])) patch[key] = next[key]
  if ((saved.story.genre ?? '') !== next.story.genre) patch.genre = next.story.genre
  const groups = [
    ['typography', saved.format.typography, next.format.typography],
    ['generation', saved.generation, next.generation],
  ] as const
  for (const [name, before, after] of groups) {
    const changed: Record<string, unknown> = {}
    const was: Record<string, unknown> = { ...before }
    for (const [key, value] of Object.entries(after)) {
      if (differs(was[key], value)) changed[key] = value
    }
    if (Object.keys(changed).length > 0) patch[name] = changed
  }
  return patch as SettingsPatch
}

/** Which draft field a form control edits, for clearing that field's server error. */
export const DRAFT_ERROR_KEY: Partial<Record<keyof BookDraft, string>> = {
  title: 'title',
  language: 'language',
  genre: 'genre',
  ageMin: 'age_range',
  ageMax: 'age_range',
  contentPages: 'content_pages',
  pageSize: 'page_size',
  bodyPt: 'format.typography.body_pt',
  minPt: 'format.typography.min_pt',
  lineHeight: 'format.typography.line_height',
  textProvider: 'generation.text_provider',
  openaiModel: 'generation.openai_model',
  designVersions: 'generation.design_versions',
  illustrationVersions: 'generation.illustration_versions',
  pilotCount: 'generation.pilot_count',
  maxRequests: 'generation.max_requests_per_run',
  localSteps: 'generation.local_steps',
  localSize: 'generation.local_size',
  localRefSize: 'generation.local_ref_size',
}
