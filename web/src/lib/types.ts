// The parts of the API's answers the UI reads. The server owns the full shapes.

export type Step = 'settings' | 'story' | 'pages' | 'characters' | 'places' | 'illustrations' | 'layout' | 'export'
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
  templates?: string[]
  typography: Typography
  front_matter?: { cover: boolean; title_page: boolean; dedication: boolean; end_page: boolean; back_cover: boolean }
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
  /** Always "local" (from older versions); `story_writer` says who writes the text. */
  text_provider: 'local'
  story_writer: StoryWriter
  /** The book's own story model (an engine model id); null: the one chosen in Settings. */
  text_model: string | null
  image_provider: 'local'
  local_engine: string
  local_quality: LocalQuality
  local_steps: number
  local_size: number
  local_ref_size: number
  design_versions: number
  illustration_versions: number
  pilot_count: number
  max_requests_per_run: number
}

/** Who writes a book's text: the story model on this computer, or OpenAI. */
export type StoryWriter = 'local' | 'openai'

/** The OpenAI key as the server describes it; the key itself is never sent. */
export interface OpenAIKeyStatus {
  saved: boolean
  where: 'keyring' | 'session' | null
  hint: string
}

export type LocalQuality = 'fast' | 'balanced' | 'best' | 'custom'

export type ModelStatus = 'missing' | 'partial' | 'ready'

export interface LocalDownload {
  state: 'idle' | 'running' | 'done' | 'failed' | 'cancelled'
  done: number
  total: number
  message: string
}

/** GET /local/readiness: can the local GPU engine run here, and what to do if not. */
export interface LocalReadiness {
  deps: boolean
  missing: string[]
  gpu: string | null
  vram_gb: number | null
  models: Record<string, ModelStatus>
  ready: boolean
  message: string
  download_bytes: number
  install_command: string
  engine: string
  download: LocalDownload
}

/** One model of the local AI engine (a fixed list in the app). */
export interface EngineModelStatus {
  id: string
  tag: string
  name: string
  bytes: number
  purpose: 'checker' | 'story'
  state: 'not_installed' | 'pulling' | 'installed' | 'failed'
  installed: boolean
  done: number
  total: number
  message: string
}

/** GET /engine: the local AI engine (an Ollama the app runs) and its models. */
export interface EngineStatus {
  state: 'not_installed' | 'installing' | 'stopped' | 'starting' | 'running' | 'failed'
  source: 'app' | 'system'
  message: string
  done: number
  total: number
  installed: boolean
  version: string
  download_bytes: number
  models: EngineModelStatus[]
}

export type CharacterKind = 'human' | 'animal' | 'other'

export type AnimalBody = 'real' | 'storybook'

export interface Character {
  id: string
  name: string
  kind: CharacterKind
  role: string
  description: string
  /** How to draw it, in English for the picture model; empty means the description is used. */
  looks: string
  /** Only meaningful when `kind` is "animal": drawn as a real animal, or as a storybook one. */
  animal_body: AnimalBody
  personality: string
  outfits: Record<string, string>
  default_outfit: string
  photos: string[]
}

export type PlaceKind = 'place' | 'thing'

/** A place or a thing (a garden, a favourite toy) that looks the same on every page. */
export interface Place {
  id: string
  name: string
  kind: PlaceKind
  description: string
  photos: string[]
}

export interface StoryInputs {
  premise: string
  tone: string
  themes: string[]
  must_include: string[]
  avoid: string[]
  /** A genre id of `lib/genres` ("horror"), or the author's own words for one; empty when not chosen. */
  genre: string
}

/** How much text a picture-book page has. */
export type PageText = 'short' | 'medium' | 'long'

export interface BookSpec {
  schema_version: 1
  id: string
  title: string
  language: string
  audience: string
  age_range: [number, number] | null
  content_pages: number
  /** Picture books only: how much text a page has, and a picture on every page (1), every 2nd or every 3rd. */
  page_text: PageText
  pictures_every: number
  page_size: string
  dedication: string
  end_text: string
  story: StoryInputs
  characters: Character[]
  places: Place[]
  style: StyleSnapshot
  format: FormatSnapshot
  generation: GenerationSettings
}

/** What PUT /books/{id}/settings takes: only the settings that changed. `typography` and
 * `generation` hold only the keys that changed; the server merges them into what it has. */
export interface SettingsPatch {
  title?: string
  language?: string
  audience?: string
  age_range?: [number, number] | null
  content_pages?: number
  page_text?: PageText
  pictures_every?: number
  page_size?: string
  dedication?: string
  end_text?: string
  /** The story's genre (`story.genre`). */
  genre?: string
  typography?: Partial<Typography>
  generation?: Partial<GenerationSettings>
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
  state: {
    current: Record<string, string>
    /** The story and plan revisions the author approved; a step is done while its current revision is the approved one. */
    step_approvals?: Partial<Record<'story' | 'plan', string>>
    test_mode?: boolean
    /** The approved reference pictures of each subject: role -> book file. */
    references?: Record<string, { revision: string; files: Record<string, string> }>
    [key: string]: unknown
  }
  read_only: boolean
  progress: Progress
  statuses: {
    references: Record<string, ItemStatus>
    /** Why a character's references are stale, in words for the author. */
    reference_reasons?: Record<string, string>
    illustrations: Record<string, ItemStatus>
    /** The pictures each subject is in, by subject id. */
    used_in?: Record<string, string[]>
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
  /** Made with the fake providers (development only). */
  test_mode?: boolean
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
  /** Where the sample picture is served from; null when there is none (the palette shows instead). */
  sample_url?: string | null
  builtin: boolean
  user: boolean
}

/** What `GET/POST /books/{id}/preset-update` says about a book's copy of a preset. */
export interface PresetUpdate {
  kind: PresetKind
  preset_id: string
  preset_name: string
  /** The preset still exists. */
  exists: boolean
  /** The preset is not what the book has. */
  differs: boolean
  changes: string[]
  /** Why the book cannot take the preset, or null. */
  blocked: string | null
  /** Names what this answer showed; a real update must send it back (null: nothing to update). */
  token: string | null
  applied: boolean
  /** What updating makes out of date. */
  stale: { characters: { id: string; name: string }[]; places: { id: string; name: string }[]; illustrations: { id: string; name: string }[] }
  book?: BookPayload
}

/** `GET /books/{id}/step-status`: what the sidebar shows for Layout and Export. */
export interface StepStatus {
  layout: { status: 'done' | 'attention' | 'todo'; errors: number }
  export: { status: 'done' | 'attention' | 'todo'; out_of_date: number }
}

export type PresetKind = 'format' | 'style'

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
  /**
   * What the run is for, so that it is found without reading its label: "story" or "plan" for
   * text, "illustrations" for a batch, "illustration:<id>" for more versions of one picture,
   * "character:<id>" for a character's designs and views.
   */
  target?: string | null
  requests?: number
  limit?: number
  failed?: number
  /** Items whose outcome is unknown: retried only when the author asks. */
  unknown?: number
  /** When the run was made (ISO, UTC). */
  created_at?: string
  /** When it reached its final state; null while it goes on (and for a log without times). */
  ended_at?: string | null
  /** Bumped on every change; a higher one is newer news. */
  seq?: number
  /** A text run written in parts (the story): the part it is on, and how many there are; with
   * `phase: 'language'` once the story is written and its language is being checked, and
   * `phase: 'cast'` while its characters and places are being read out of it. A run on
   * the local story model adds the words of the answer written so far. While a run (a story or a
   * picture run) waits for the graphics card, `waiting` says what holds it: the pictures or a
   * story, of any book. */
  progress?: { part?: number; parts?: number; phase?: 'language' | 'cast'; words?: number; waiting?: CardHolder } | null
}

/** What holds the graphics card: a picture run, or a story model's run. */
export type CardHolder = 'pictures' | 'story'

export type ItemState = 'pending' | 'running' | 'complete' | 'failed' | 'unknown' | 'cancelled'

/** One line of a run's history. `at` is null for a log written before events had times. */
export interface TimelineEntry {
  at: string | null
  kind: 'started' | 'phase' | 'paused' | 'resumed' | 'cancelled' | 'finished' | 'failed' | 'unknown'
  text: string
  /** For a `phase` entry (a run whose pictures are checked): which phase, and which try of it. */
  phase?: 'making' | 'checking' | 'remaking'
  try?: number
}

/** One item of a run: "Page 3, version 2", with its outcome and where to open its picture. */
export interface RunItem {
  index: number
  label: string
  state: ItemState
  error: string | null
  open: { step: 'illustrations' | 'characters' | 'places'; id: string } | null
}

/** `GET /api/books/{id}/jobs/{run_id}`. */
export interface RunDetails {
  run: JobRun & { created_at: string; ended_at: string | null }
  timeline: TimelineEntry[]
  items: RunItem[]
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

/** What the picture checker found. Absent on a picture that was never to be checked. */
export interface PictureCheck {
  status: 'passed' | 'failed' | 'unsure' | 'not_checked'
  problems: string[]
  tries?: number
}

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
  /** The picture check of a scene or cover version. */
  check?: PictureCheck
}

export interface CandidateList {
  target: string
  selected: string | null
  candidates: CandidateInfo[]
}

// ----------------------------------------------------------------- story and pages

export type ApprovalStatus = 'approved' | 'changes_not_approved' | 'not_approved'

export interface Approval {
  status: ApprovalStatus
  label: string
  /** The revision that was approved, even if the step has changed since. */
  revision: string | null
}

export interface RevisionInfo {
  rev: string
  created_at: string
  current: boolean
  approved: boolean
  summary: string
}

export interface StoryLine {
  speaker: string
  text: string
}

export interface CastMember {
  character_id: string
  outfit: string
}

export interface StoryBeat {
  id: string
  narration: string
  lines: StoryLine[]
  action: string
  location: string
  time: string
  cast: CastMember[]
}

export interface StoryDraft {
  outline: {
    title_suggestion: string
    beats: { id: string; summary: string }[]
    continuity: string[]
    // the story's shape; missing in outlines made before it was asked for
    premise_line?: string
    arc?: string[]
    setups?: { setup_beat: string; payoff_beat: string; what: string }[]
    // how each character talks, by character id; missing in older outlines
    voices?: Record<string, string>
  }
  beats: StoryBeat[]
  suggested_characters: Character[]
  /** Parts of the story the language check could not check; missing in older drafts. */
  unchecked_language_parts?: number
  /** The cards the app made from the story, as it made them; missing in older drafts. */
  found_characters?: Character[]
  found_places?: Place[]
  /** The characters and places could not be read out of the story. */
  cast_not_found?: boolean
}

/** `GET /api/books/{id}/story`; every change answers with the same shape. */
export interface StoryView {
  revision: string | null
  draft: StoryDraft | null
  revisions: RevisionInfo[]
  approval: Approval
  /** Proposals from the model that are not in Characters yet. */
  suggested_characters: Character[]
  /** Ids the story names that the book does not declare. */
  missing_characters: string[]
  /** The book is written locally, and the local AI engine or a story model is not installed. */
  story_model_missing?: boolean
  book: BookPayload
}

export interface Crop {
  /** Where the focus is on the picture, 0 to 1 from the left and the top. */
  focus_x: number
  focus_y: number
  /** 1 (the whole picture) to 4. */
  zoom: number
}

/** A speech bubble in normalized panel coordinates (each 0 to 1 of the panel). */
export interface PlanBubble {
  id: string
  line_index: number
  x: number
  y: number
  w: number
  h: number
  tail_x: number
  tail_y: number
}

export interface PlanPanel {
  id: string
  beat_ids: string[]
  /** null on a text-only page, which has no picture. */
  illustration_id: string | null
  narration: string
  lines: StoryLine[]
  bubbles?: PlanBubble[]
  crop?: Crop
  [key: string]: unknown
}

export interface PlanPage {
  id: string
  template: string
  panels: PlanPanel[]
}

export interface PlanIllustration {
  id: string
  kind: 'scene' | 'cover' | 'back_cover'
  description: string
  cast: CastMember[]
  aspect_ratio: number
}

export interface PagePlan {
  pages: PlanPage[]
  illustrations: PlanIllustration[]
}

/** A rule the plan breaks; `page_id` is null when it is about the plan as a whole. */
export interface PlanProblem {
  page_id: string | null
  message: string
  /** Shown at its page, but blocks nothing (a speaker who is not in the picture). */
  warning?: boolean
}

/** `GET /api/books/{id}/plan`; every change answers with the same shape. */
export interface PlanView {
  revision: string | null
  plan: PagePlan | null
  revisions: RevisionInfo[]
  approval: Approval
  problems: PlanProblem[]
  story_revision: string | null
  story_beats: number
  /** Pages that show a beat the story no longer has: their text could not follow the story. */
  out_of_date_pages: string[]
  /** The local AI engine or a story model is not installed: the pages cannot be planned. */
  story_model_missing?: boolean
  book: BookPayload
}

// ------------------------------------------------------------------- illustrations

/** The chosen version of a picture, as `GET /illustrations` lists it. */
export interface ChosenPicture {
  id: string
  path: string
  created_at: string
  provider: string | null
  model: string | null
  check?: PictureCheck
}

export interface IllustrationInfo {
  id: string
  kind: 'scene' | 'cover' | 'back_cover'
  /** "Cover", "Back cover", "Page 3": what the author calls it. */
  name: string
  description: string
  cast: CastMember[]
  aspect_ratio: number
  status: ItemStatus
  /** Why the chosen picture is out of date, in words; null unless it is. */
  stale_reason: string | null
  selected: ChosenPicture | null
  candidate_count: number
  /** Versions made from older inputs than the picture is now. */
  stale_candidates: number
  pilot: boolean
  /** Every version made so far, oldest first. */
  versions?: { id: string; path: string }[]
  /** A run that is still going has this picture to make. */
  making?: boolean
  /** The words printed with the picture (the narration and lines of its panels; the title on the cover). */
  text?: string
  /** The ids of the places and things in the picture, in order. */
  places?: string[]
  /** "light" sends one reference image per character, so that a crowded picture fits the engine. */
  reference_detail?: 'full' | 'light'
  /** How many reference images the picture would carry. */
  needed?: number
  /** How many the picture engine takes; null when the engine cannot be read. */
  limit?: number | null
}

export interface ApprovalsNeeded {
  needed: boolean
  story: ApprovalStatus
  plan: ApprovalStatus
}

/** `GET /api/books/{id}/illustrations`; every change answers with the same shape. */
export interface IllustrationsView {
  plan_revision: string | null
  illustrations: IllustrationInfo[]
  pilot: { ids: string[]; ok: boolean; count: number }
  /** The pictures "Generate all" would make now (the ones with no version yet). */
  remaining: string[]
  image_provider: 'local'
  versions: number
  limit: number
  approvals: ApprovalsNeeded
  /** The stale pictures by the subject whose new look made them stale; `_other`: any other reason. */
  stale_by?: Record<string, string[]>
  book?: BookPayload
}

/** `POST /illustrations/estimate`: what a batch would do, exactly as it will be submitted. */
export interface BatchEstimate {
  ids: string[]
  scenes: number
  versions: number
  requests: number
  provider: 'local'
  /** The new pictures will be checked (a failed one is made again, within the run's limit). */
  checked: boolean
  limit: number
  over_limit: boolean
  /** How many requests come after the run's limit and would not be made. */
  after_limit: number
  approvals: ApprovalsNeeded
  pilot_ok: boolean
  /** The story and plan revisions the count was worked out from; a start sends them back. */
  story_revision: string | null
  plan_revision: string | null
  /** Pictures that need more reference images than the engine takes (only when the engine can be read). */
  over_budget?: string[]
}

export type BatchScope = 'ids' | 'pilot' | 'remaining'

/** `POST /images/cleanup`. */
export interface CleanupAnswer {
  count: number
  bytes: number
  deleted: boolean
  /** The pictures the dry run found; deleting sends this list back and deletes only those. */
  paths: string[]
}

// ------------------------------------------------------------------------ layout and export

/** One page of the PDF, as `GET /preview/pages` lists it (`number` is what `preview?page=` takes). */
export interface Sheet {
  number: number
  kind: 'cover' | 'title' | 'dedication' | 'content' | 'end' | 'back_cover'
  page_id: string
  side: 'left' | 'right'
  half: 'left' | 'right' | null
}

/** What the story says in one beat, as the Layout text editor edits it. */
export interface BeatText {
  id: string
  narration: string
  lines: StoryLine[]
}

/** `GET /api/books/{id}/layout`; every layout change answers with the same shape. */
export interface LayoutView extends PlanView {
  /** The beats behind each panel, by panel id. Page text is edited here, not on the panel. */
  beats: Record<string, BeatText[]>
  pages: Sheet[]
  /** The chosen picture of each illustration (null: none yet) and whether it is out of date. */
  pictures: Record<string, { path: string; status: ItemStatus } | null>
  story_approval: Approval
  /** After a template change: the pictures that go out of date because their shape changes. */
  stales?: string[]
  dry_run?: boolean
}

export type Severity = 'error' | 'warning' | 'info'

/** One thing the checks found. `step` is where it is fixed and `target` what to focus there. */
export interface CheckIssue {
  code: string
  severity: Severity
  message: string
  step: Step
  target: string | null
  page_id: string | null
  [key: string]: unknown
}

/** `GET /api/books/{id}/checks`. */
export interface ChecksView {
  issues: CheckIssue[]
  draft: boolean
  errors: number
  warnings: number
  export_fingerprint: string | null
}

/** One export in `GET /api/books/{id}/exports` (newest first). Files are book-relative. */
export interface ExportInfo {
  name: string
  dir: string
  created_at: string | null
  draft: boolean
  files: Record<string, string>
  export_fingerprint: string | null
  /** The book is unchanged since this export was made. */
  up_to_date: boolean
  issues: CheckIssue[]
}

/** One choice in a `Select` dropdown. */
export interface SelectOption {
  value: string
  label: string
  disabled?: boolean
}

