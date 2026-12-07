// Shapes copied from what the Python API returns, for the component tests.
import type { BookPayload, BookSpec, SettingsPatch } from './lib/types'

export function makeSpec(overrides: Partial<BookSpec> = {}): BookSpec {
  return {
    schema_version: 1,
    id: 'moon-rabbit',
    title: 'Moon Rabbit',
    language: 'en',
    audience: 'children',
    age_range: [4, 7],
    content_pages: 12,
    page_size: 'square-210',
    dedication: '',
    end_text: 'The end',
    story: { premise: '', tone: '', themes: [], must_include: [], avoid: [], genre: '' },
    characters: [],
    places: [],
    style: { id: 'storybook', name: 'Storybook', description: '', prompt: '', avoid: '', palette: [] },
    format: {
      id: 'square-picture-book',
      name: 'Square picture book',
      description: '',
      kind: 'picture_book',
      page_sizes: { 'square-210': [210, 210], 'square-150': [150, 150] },
      default_page_size: 'square-210',
      typography: { font: 'serif', body_pt: 16, min_pt: 11, line_height: 1.35 },
    },
    generation: {
      text_provider: 'anthropic',
      text_model: null,
      image_provider: 'openai',
      openai_model: 'gpt-image-2.5-flare',
      openai_quality: 'medium',
      local_engine: '',
      local_quality: 'balanced',
      local_steps: 4,
      local_size: 1024,
      local_ref_size: 512,
      design_versions: 3,
      illustration_versions: 3,
      pilot_count: 3,
      max_requests_per_run: 100,
    },
    ...overrides,
  }
}

/** What the server answers to PUT /settings: the saved spec with the patch merged in. */
export function applySettings(base: BookSpec, patch: SettingsPatch): BookSpec {
  const { typography, generation, genre, ...scalars } = patch
  return {
    ...base,
    ...scalars,
    story: genre === undefined ? base.story : { ...base.story, genre },
    format: { ...base.format, typography: { ...base.format.typography, ...typography } },
    generation: { ...base.generation, ...generation },
  }
}

export function makePayload(overrides: Partial<BookPayload> = {}): BookPayload {
  return {
    spec: makeSpec(),
    state: { current: {} },
    read_only: false,
    progress: { step: 'characters', chosen: 0, total: 0, stale: 0, label: 'Add your characters' },
    statuses: { references: {}, illustrations: {} },
    ...overrides,
  }
}

export const presets = {
  formats: [
    {
      id: 'square-picture-book',
      name: 'Square picture book',
      description: 'A square book for little hands.',
      kind: 'picture_book' as const,
      page_sizes: { 'square-210': [210, 210] as [number, number] },
      default_page_size: 'square-210',
      builtin: true,
      user: false,
    },
    {
      id: 'a4-comic',
      name: 'A4 comic',
      description: 'Panels on A4 pages.',
      kind: 'comic' as const,
      page_sizes: { a4: [210, 297] as [number, number] },
      default_page_size: 'a4',
      builtin: true,
      user: false,
    },
  ],
  styles: [
    { id: 'anime-film', name: 'Anime film', description: 'Lush painted skies.', palette: ['#7fb7e6', '#f6d38a'], sample: null, builtin: true, user: false },
    { id: 'storybook', name: 'Storybook', description: 'Warm gouache.', palette: ['#e98f7a', '#2f3e5c'], sample: null, builtin: true, user: false },
  ],
}

export const prefs = {
  default_format: 'square-picture-book',
  default_style: 'anime-film',
  default_language: 'en',
  default_audience: 'children',
  default_content_pages: 12,
  text_provider: 'local',
  story_model: 'qwen3.5:9b',
  text_model: null,
  image_provider: 'openai',
  openai_model: 'gpt-image-2.5-flare',
  openai_quality: 'medium',
  local_engine: '',
  local_quality: 'balanced',
  local_steps: 4,
  local_size: 1024,
  local_ref_size: 512,
  design_versions: 3,
  illustration_versions: 3,
  pilot_count: 3,
  max_requests_per_run: 100,
  openai_concurrency: 2,
  books_dir: '/home/a/Documents/BookCreator',
  cache_dir: '/home/a/.cache/bookcreator',
}
