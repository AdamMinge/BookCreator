// The global settings form: which preference each control edits, and how it is read and checked.
// Pictures are always made on this computer; stories are too, unless OpenAI is chosen to write them.
// The local story model (Local AI engine) and the OpenAI key have sections that save by themselves.

import { WHOLE_NUMBER, wholeNumber, type Errors } from './validate'

export type Prefs = Record<string, unknown>

export type Kind = 'text' | 'optional-text' | 'int'
export interface PrefField {
  key: string
  kind: Kind
  required?: boolean
  message?: string
}

export const FIELDS: PrefField[] = [
  { key: 'story_writer', kind: 'text', required: true },
  { key: 'openai_text_model', kind: 'text', required: true, message: 'Enter a model name, such as gpt-6-luna.' },
  { key: 'local_engine', kind: 'text' },
  { key: 'local_quality', kind: 'text', required: true },
  { key: 'local_steps', kind: 'int' },
  { key: 'local_size', kind: 'int' },
  { key: 'local_ref_size', kind: 'int' },
  { key: 'design_versions', kind: 'int' },
  { key: 'illustration_versions', kind: 'int' },
  { key: 'pilot_count', kind: 'int' },
  { key: 'max_requests_per_run', kind: 'int' },
  { key: 'default_format', kind: 'text', required: true, message: 'Choose a format.' },
  { key: 'default_style', kind: 'text', required: true, message: 'Choose an art style.' },
  { key: 'default_language', kind: 'text', required: true, message: 'Choose a language.' },
  { key: 'default_audience', kind: 'text' },
  { key: 'default_content_pages', kind: 'int' },
  { key: 'default_page_text', kind: 'text', required: true },
  { key: 'default_pictures_every', kind: 'int' },
  { key: 'books_dir', kind: 'text', required: true, message: 'Choose a folder for new books.' },
  { key: 'cache_dir', kind: 'text', required: true, message: 'Choose a folder for the cache.' },
]

export function toDraft(prefs: Prefs): Record<string, string> {
  const draft: Record<string, string> = {}
  for (const f of FIELDS) draft[f.key] = prefs[f.key] == null ? '' : String(prefs[f.key])
  return draft
}

export function validate(draft: Record<string, string>): Errors {
  const errors: Errors = {}
  for (const f of FIELDS) {
    const text = draft[f.key] ?? ''
    if (f.kind === 'int' && wholeNumber(text) === null) errors[f.key] = WHOLE_NUMBER
    else if (f.required && !text.trim()) errors[f.key] = f.message ?? 'This cannot be empty.'
  }
  return errors
}

function value(f: PrefField, text: string): unknown {
  if (f.kind === 'int') return Number(text.trim())
  if (f.kind === 'optional-text') return text.trim() === '' ? null : text.trim()
  return text.trim()
}

/** The preferences that differ from `saved`, leaving out every field that has an error. */
export function changes(saved: Prefs, draft: Record<string, string>, errors: Errors): Prefs {
  const out: Prefs = {}
  for (const f of FIELDS) {
    if (f.key in errors) continue
    const next = value(f, draft[f.key] ?? '')
    const before = saved[f.key] ?? null
    // a null value means "the default": an untouched empty box is not a change
    if (next !== before && !(next === null && before === null)) out[f.key] = next
  }
  return out
}
