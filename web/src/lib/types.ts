// The parts of the API's answers the UI reads. The server owns the full shapes.

export type Step = 'settings' | 'characters' | 'story' | 'pages' | 'illustrations' | 'layout' | 'export'
export type ItemStatus = 'missing' | 'fresh' | 'stale' | 'accepted'

export interface Typography {
  font: 'serif' | 'sans' | 'comic'
  body_pt: number
  min_pt: number
  line_height: number
}

export interface FormatSnapshot {
  id: string
  name: string
  description: string
  kind: 'picture_book' | 'comic'
  page_sizes: Record<string, [number, number]>
  default_page_size: string
  typography: Typography
  [key: string]: unknown
}

export interface StyleSnapshot {
  id: string
  name: string
  description: string
  palette: string[]
  [key: string]: unknown
}

export interface GenerationSettings {
  text_provider: string
  text_model: string | null
  image_provider: 'openai' | 'local'
  openai_model: string
  openai_quality: 'low' | 'medium' | 'high'
  local_engine: string
  design_versions: number
  illustration_versions: number
  pilot_count: number
  max_requests_per_run: number
}

export type CharacterKind = 'human' | 'animal' | 'other'

export interface Character {
  id: string
  name: string
  kind: CharacterKind
  role: string
  description: string
  personality: string
  outfits: Record<string, string>
  default_outfit: string
  photos: string[]
  use_photos_with_openai: boolean
}

export interface BookSpec {
  schema_version: 1
  id: string
  title: string
  language: string
  audience: string
  age_range: [number, number] | null
  content_pages: number
  page_size: string
  dedication: string
  end_text: string
  story: Record<string, unknown>
  characters: Character[]
  style: StyleSnapshot
  format: FormatSnapshot
  generation: GenerationSettings
}

export interface Progress {
  step: Step
  chosen: number
  total: number
  stale: number
  label: string
}

export interface BookPayload {
  spec: BookSpec
  state: { current: Record<string, string>; [key: string]: unknown }
  read_only: boolean
  progress: Progress
  statuses: {
    references: Record<string, ItemStatus>
    /** Why a character's references are stale, in words for the author. */
    reference_reasons?: Record<string, string>
    illustrations: Record<string, ItemStatus>
  }
}

export interface LibraryBook {
  path: string
  title: string
  format_name: string
  content_pages: number | null
  cover: string | null
  /** A thumbnail of the book's picture, or null while it has none. */
  cover_url?: string | null
  progress_label: string
  missing: boolean
  book_id: string | null
}

export interface FormatPresetInfo {
  id: string
  name: string
  description: string
  kind: 'picture_book' | 'comic'
  page_sizes: Record<string, [number, number]>
  default_page_size: string
  builtin: boolean
  user: boolean
}

export interface StylePresetInfo {
  id: string
  name: string
  description: string
  palette: string[]
  sample: string | null
  builtin: boolean
  user: boolean
}

export type PresetKind = 'format' | 'style'

export interface SecretInfo {
  source: 'env' | 'keyring' | 'session' | null
  hint: string
}

/** A job run as pushed over the event socket (see the job queue). */
export interface JobRun {
  run_id: string
  label: string
  state: 'pending' | 'running' | 'paused' | 'cancelled' | 'complete' | 'failed' | 'unknown'
  done: number
  total: number
  current: string | null
  error: string | null
  kind?: 'images' | 'text'
  requests?: number
  limit?: number
  failed?: number
  /** Items whose outcome is unknown: retried only when the author asks. */
  unknown?: number
  /** Bumped on every change; a higher one is newer news. */
  seq?: number
}

export type JobAction = 'pause' | 'resume' | 'cancel' | 'retry-unknown'

/** `GET /api/books/{id}/jobs`. */
export interface JobSnapshot {
  active: boolean
  runs: JobRun[]
  counts: Record<string, number>
  current: { run_id: string; label: string }[]
  errors: { run_id: string; label: string; error: string }[]
}

export type ViewRole = 'face' | 'body' | 'three_quarter'

/** One picture a job made, as listed by `GET /api/books/{id}/candidates`. */
export interface CandidateInfo {
  id: string
  path: string
  created_at: string
  provider: string | null
  model: string | null
  /** What it was made from has changed since. */
  stale: boolean
  /** For a view: the design it was made from. */
  from_design?: string | null
}

export interface CandidateList {
  target: string
  selected: string | null
  candidates: CandidateInfo[]
}
