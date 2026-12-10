<script lang="ts">
  import { message } from '../../lib/errors'
  import { onDestroy, onMount } from 'svelte'
  import ConfirmDialog from '../../components/ConfirmDialog.svelte'
  import FormField from '../../components/FormField.svelte'
  import GenreSelect from '../../components/GenreSelect.svelte'
  import LanguageSelect from '../../components/LanguageSelect.svelte'
  import PageTextFields from '../../components/PageTextFields.svelte'
  import Select from '../../components/Select.svelte'
  import SaveState from '../../components/SaveState.svelte'
  import StepFooter from '../../components/StepFooter.svelte'
  import StepHeader from '../../components/StepHeader.svelte'
  import { api, ApiError } from '../../lib/api'
  import { createAutosave } from '../../lib/autosave'
  import { DRAFT_ERROR_KEY, buildSpec, settingsPatch, toDraft, validateDraft, type BookDraft } from '../../lib/bookForm'
  import { focusTarget } from '../../lib/focus'
  import { continueTo } from '../../lib/steps'
  import { FONTS, LOCAL_QUALITIES, STORY_WRITERS } from '../../lib/choices'
  import type { BookPayload, BookSpec, CleanupAnswer, EngineStatus, PresetKind, PresetUpdate, SelectOption } from '../../lib/types'
  import { errorFor, type Errors } from '../../lib/validate'

  let {
    bookId,
    book,
    onsaved,
    focus = null,
  }: { bookId: string; book: BookPayload; onsaved: (payload: BookPayload) => void; focus?: string | null } = $props()

  // An issue in Export can lead to a field here ("dedication", "end_text").
  onMount(() => {
    focusTarget(focus)
  })

  // The form owns what is being edited. `saved` is what the server last confirmed.
  // svelte-ignore state_referenced_locally
  let saved: BookSpec = $state(book.spec)
  // svelte-ignore state_referenced_locally
  let draft: BookDraft = $state(toDraft(book.spec))
  let serverErrors: Errors = $state({})
  let conflict = $state(false)
  const readOnly = $derived(book.read_only)

  const clientErrors = $derived(validateDraft(draft, saved))
  const errors = $derived({ ...serverErrors, ...clientErrors })
  // Advanced is closed until the author opens it, but never while one of its fields has an error.
  let advancedOpen = $state(false)
  const advancedErrors = $derived(Object.keys(errors).some((key) => key.startsWith('generation.')))
  $effect(() => {
    if (advancedErrors) advancedOpen = true // and it stays open once the mistake is fixed
  })
  const known = new Set(Object.values(DRAFT_ERROR_KEY))
  const unplaced = $derived(
    Object.entries(serverErrors).filter(([key]) => ![...known].some((k) => key === k || key.startsWith(`${k}.`))),
  )

  const autosave = createAutosave(async () => {
    const problems = validateDraft(draft, saved)
    // a field the server refused stays out until it is edited again
    const patch = settingsPatch(saved, buildSpec(saved, draft, { ...problems, ...serverErrors }))
    if (Object.keys(patch).length > 0) {
      try {
        // only what changed: the server merges it into the book as it is now
        const payload = await api.put<BookPayload>(`/books/${bookId}/settings`, patch)
        saved = payload.spec
        serverErrors = {}
        conflict = false
        onsaved(payload)
      } catch (e) {
        if (e instanceof ApiError && e.status === 422) {
          serverErrors = e.fields ?? {}
          return false
        }
        if (e instanceof ApiError && e.code === 'changed_on_disk') conflict = true
        throw e
      }
    }
    return Object.keys(problems).length === 0 && Object.keys(serverErrors).length === 0
  })
  let reloading = $state(false)
  let reloadError = $state<string | null>(null)

  /** After the book changed on disk: take the disk's version and start again from it. */
  async function reload(): Promise<void> {
    reloading = true
    reloadError = null
    try {
      const payload = await api.post<BookPayload>(`/books/${bookId}/reload`)
      saved = payload.spec
      draft = toDraft(payload.spec)
      serverErrors = {}
      conflict = false
      autosave.reset()
      onsaved(payload)
    } catch (e) {
      reloadError = message(e, 'Could not reload the book.')
    } finally {
      reloading = false
    }
  }
  const saveState = autosave.state
  const saveError = autosave.error

  function edited(event: Event): void {
    touched((event.target as HTMLElement).getAttribute('name') as keyof BookDraft | null)
  }

  /** A field was edited: a refusal the server gave for it is cleared, and the change is saved soon. */
  function touched(name: keyof BookDraft | null): void {
    const key = name ? DRAFT_ERROR_KEY[name] : undefined
    if (key) {
      const rest = { ...serverErrors }
      for (const k of Object.keys(rest)) if (k === key || k.startsWith(`${key}.`)) delete rest[k]
      serverErrors = rest
    }
    autosave.schedule()
  }

  onDestroy(() => {
    void autosave.flush()
    autosave.destroy()
  })

  const err = (key: string) => errorFor(errors, key) ?? null

  // The story model: the one chosen in Settings, or one of the engine's story models for this
  // book only. The list comes from the engine; if it cannot be read, the book's own choice still
  // shows by its id.
  let storyModels = $state<SelectOption[]>([])
  onMount(async () => {
    try {
      const engine = await api.get<EngineStatus>('/engine')
      storyModels = (engine?.models ?? [])
        .filter((m) => m.purpose === 'story')
        .map((m) => ({ value: m.id, label: m.installed ? m.name : `${m.name} (not installed)` }))
    } catch {
      storyModels = [] // not knowing the list is not a reason to stop the form
    }
  })
  const storyOptions = $derived.by((): SelectOption[] => {
    const options = [{ value: '', label: 'The one chosen in Settings' }, ...storyModels]
    const own = draft.textModel
    return own && !options.some((o) => o.value === own) ? [...options, { value: own, label: own }] : options
  })

  // Clean up unused images: count first, delete only after the author confirms.
  let cleaning = $state(false)
  let cleanupAsk = $state<CleanupAnswer | null>(null)
  let cleanupMessage = $state<string | null>(null)
  let cleanupError = $state<string | null>(null)

  const plural = (n: number) => `${n} unused ${n === 1 ? 'picture' : 'pictures'}`
  function sizeOf(bytes: number): string {
    if (bytes < 1024) return `${bytes} B`
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  }

  async function cleanup(dry_run: boolean, paths?: string[]): Promise<CleanupAnswer | undefined> {
    cleanupError = null
    cleaning = true
    try {
      return await api.post<CleanupAnswer>(
        `/books/${encodeURIComponent(bookId)}/images/cleanup`,
        paths ? { dry_run, paths } : { dry_run },
      )
    } catch (e) {
      cleanupError = message(e, 'Could not clean up the pictures.')
      return undefined
    } finally {
      cleaning = false
    }
  }

  async function startCleanup(): Promise<void> {
    cleanupMessage = null
    const found = await cleanup(true)
    if (!found) return
    if (found.count === 0) cleanupMessage = 'There are no unused pictures to delete.'
    else cleanupAsk = found
  }

  async function confirmCleanup(choice: string): Promise<void> {
    const asked = cleanupAsk
    cleanupAsk = null
    if (choice !== 'delete' || !asked) return
    const done = await cleanup(false, asked.paths) // only the pictures that were counted
    if (done) cleanupMessage = `Deleted ${plural(done.count)} (${sizeOf(done.bytes)}).`
  }

  // Based on a preset: the book keeps its own copy; only this button takes the preset's version.
  const PRESET_WORDS: Record<PresetKind, string> = { style: 'art style', format: 'format' }
  const CHANGE_WORDS: Record<string, string> = {
    name: 'name',
    description: 'description',
    prompt: 'art style prompt',
    avoid: 'things to avoid',
    palette: 'palette',
    sample: 'sample picture',
    bleed_mm: 'bleed',
    safe_margin_mm: 'safe margin',
    page_sizes: 'page sizes',
    default_page_size: 'default page size',
    templates: 'page templates',
    kind: 'kind',
    'typography.font': 'font',
    'typography.body_pt': 'text size',
    'typography.min_pt': 'smallest text size',
    'typography.line_height': 'line height',
  }
  const changeWord = (key: string): string =>
    CHANGE_WORDS[key] ?? (key.startsWith('local') ? 'local engine style (LoRA)' : key.startsWith('comic') ? 'comic panels' : key.startsWith('front_matter') ? 'pages around the story' : 'other settings')
  const changeList = (changes: string[]): string => [...new Set(changes.map(changeWord))].join(', ')

  let presetInfo = $state<Record<PresetKind, PresetUpdate | null>>({ style: null, format: null })
  let presetAsk = $state<PresetUpdate | null>(null)
  let presetMoved = $state(false) // the preset changed while the dialog was open
  let presetError = $state<string | null>(null)
  let presetWorking = $state(false)

  async function loadPresetInfo(): Promise<void> {
    for (const kind of ['style', 'format'] as const) {
      try {
        const info = await api.get<PresetUpdate>(`/books/${encodeURIComponent(bookId)}/preset-update/${kind}`)
        presetInfo[kind] = info ?? null
      } catch {
        presetInfo[kind] = null // not knowing is not a reason to stop the form
      }
    }
  }
  onMount(() => void loadPresetInfo())

  async function startPresetUpdate(kind: PresetKind): Promise<void> {
    presetError = null
    presetWorking = true
    try {
      await autosave.flush() // what was just typed is saved first, so that nothing is lost
      const answer = await api.post<PresetUpdate>(`/books/${encodeURIComponent(bookId)}/preset-update`, { kind, dry_run: true })
      presetMoved = false
      if (answer) presetAsk = answer
    } catch (e) {
      presetError = message(e, 'Could not look at the preset.')
    } finally {
      presetWorking = false
    }
  }

  const staleCount = (a: PresetUpdate) => a.stale.characters.length + a.stale.places.length + a.stale.illustrations.length

  async function confirmPresetUpdate(choice: string): Promise<void> {
    const asked = presetAsk
    presetAsk = null
    if (choice !== 'update' || !asked) return
    presetWorking = true
    try {
      const done = await api.post<PresetUpdate>(`/books/${encodeURIComponent(bookId)}/preset-update`, {
        kind: asked.kind,
        dry_run: false,
        token: asked.token,
      })
      if (done?.book) {
        saved = done.book.spec
        draft = toDraft(done.book.spec)
        serverErrors = {}
        autosave.reset()
        onsaved(done.book)
      }
      await loadPresetInfo()
    } catch (e) {
      if (e instanceof ApiError && e.code === 'preset_changed') {
        // nothing was changed: look again and let the author decide on what is true now
        try {
          const fresh = await api.post<PresetUpdate>(`/books/${encodeURIComponent(bookId)}/preset-update`, { kind: asked.kind, dry_run: true })
          if (fresh) {
            presetMoved = true
            presetAsk = fresh
          }
        } catch (again) {
          presetError = message(again, 'Could not look at the preset.')
        }
      } else {
        presetError = message(e, 'Could not update from the preset.')
      }
    } finally {
      presetWorking = false
    }
  }
</script>

<form class="settings" oninput={edited} onchange={edited} onsubmit={(e) => e.preventDefault()} novalidate>
  <StepHeader title="Book settings">
    {#snippet intro()}
      Based on the {saved.format.name} format and the {saved.style.name} style. Changes here only affect this book.
    {/snippet}
    {#snippet tools()}<SaveState state={readOnly ? 'saved' : $saveState} message={$saveError} />{/snippet}
  </StepHeader>

  {#if conflict}
    <div class="banner warning" role="alert">
      The book was changed outside BookCreator, so your last edit was not saved. Reload the book to see
      its current version, then repeat your edit.
      <button type="button" class="btn small" disabled={reloading} onclick={reload}>Reload book</button>
      {#if reloadError}<p class="reload-error">{reloadError}</p>{/if}
    </div>
  {/if}
  {#if errors['']}<div class="banner error" role="alert">{errors['']}</div>{/if}
  {#each unplaced as [key, message] (key)}
    {#if key !== ''}<div class="banner error" role="alert">{key}: {message}</div>{/if}
  {/each}

  <fieldset disabled={readOnly}>
    <legend><h2>About the book</h2></legend>
    <div class="grid">
      <FormField label="Title" id="f-title" error={err('title')}>
        {#snippet children({ id, invalid, describedby })}
          <input {id} name="title" class="input" bind:value={draft.title} aria-invalid={invalid} aria-describedby={describedby} />
        {/snippet}
      </FormField>
      <FormField label="Language" id="f-language" error={err('language')} hint="The language the story is written in.">
        {#snippet children({ id, invalid, describedby })}
          <LanguageSelect {id} bind:value={draft.language} {invalid} {describedby} onchange={() => touched('language')} />
        {/snippet}
      </FormField>
      <FormField label="Audience" id="f-audience" hint="Who the book is for, in your own words.">
        {#snippet children({ id, describedby })}
          <input {id} name="audience" class="input" bind:value={draft.audience} aria-describedby={describedby} />
        {/snippet}
      </FormField>
      <FormField label="Genre" id="f-genre" error={err('genre')} hint="Sets the tone of the story; the audience decides how dark it may get.">
        {#snippet children({ id, describedby })}
          <GenreSelect {id} name="genre" bind:value={draft.genre} {describedby} onchange={() => touched('genre')} />
        {/snippet}
      </FormField>
      <div class="ages">
        <FormField label="Youngest reader (years)" id="f-age-min" error={err('age_range')}>
          {#snippet children({ id, invalid, describedby })}
            <input {id} name="ageMin" class="input" inputmode="numeric" bind:value={draft.ageMin} aria-invalid={invalid} aria-describedby={describedby} />
          {/snippet}
        </FormField>
        <FormField label="Oldest reader (years)" id="f-age-max">
          {#snippet children({ id })}
            <input {id} name="ageMax" class="input" inputmode="numeric" bind:value={draft.ageMax} />
          {/snippet}
        </FormField>
      </div>
      <div class="field">
        <span class="field-label">Number of story pages</span>
        <p class="readonly" data-testid="page-count">{book.spec.content_pages}</p>
        <p class="hint">
          Not counting the cover and front matter. <a href="#/book/{encodeURIComponent(bookId)}/pages">Change it in Pages</a>.
        </p>
      </div>
      <FormField label="Dedication" id="f-dedication">
        {#snippet children({ id })}
          <input {id} name="dedication" data-focus="dedication" class="input" bind:value={draft.dedication} />
        {/snippet}
      </FormField>
      <FormField label="Closing line" id="f-end" hint="Shown on the last page, for example “The end”.">
        {#snippet children({ id, describedby })}
          <input {id} name="endText" data-focus="end_text" class="input" bind:value={draft.endText} aria-describedby={describedby} />
        {/snippet}
      </FormField>
    </div>
  </fieldset>

  <fieldset disabled={readOnly}>
    <legend><h2>Pages and type</h2></legend>
    <div class="grid">
      {#if saved.format.kind !== 'comic'}
        <PageTextFields
          prefix="f"
          bind:pageText={draft.pageText}
          bind:picturesEvery={draft.picturesEvery}
          note="Used when the story is next written and its pages planned."
          onchange={touched}
        />
      {/if}
      <FormField label="Page size" id="f-size" error={err('page_size')}>
        {#snippet children({ id, invalid, describedby })}
          <Select
            {id}
            bind:value={draft.pageSize}
            options={Object.entries(saved.format.page_sizes).map(([size, [w, h]]) => ({ value: size, label: `${size} (${w} × ${h} mm)` }))}
            {invalid}
            {describedby}
            onchange={() => touched('pageSize')}
          />
        {/snippet}
      </FormField>
      <FormField label="Font" id="f-font">
        {#snippet children({ id })}
          <Select
            {id}
            bind:value={draft.font}
            options={FONTS.map((f) => ({ value: f.id, label: f.label }))}
            onchange={() => touched('font')}
          />
        {/snippet}
      </FormField>
      <FormField label="Text size (pt)" id="f-body" error={err('format.typography.body_pt')}>
        {#snippet children({ id, invalid, describedby })}
          <input {id} name="bodyPt" class="input" inputmode="decimal" bind:value={draft.bodyPt} aria-invalid={invalid} aria-describedby={describedby} />
        {/snippet}
      </FormField>
      <FormField label="Smallest text size (pt)" id="f-min" error={err('format.typography.min_pt')} hint="Text is never shrunk below this.">
        {#snippet children({ id, invalid, describedby })}
          <input {id} name="minPt" class="input" inputmode="decimal" bind:value={draft.minPt} aria-invalid={invalid} aria-describedby={describedby} />
        {/snippet}
      </FormField>
      <FormField label="Line height" id="f-line" error={err('format.typography.line_height')}>
        {#snippet children({ id, invalid, describedby })}
          <input {id} name="lineHeight" class="input" inputmode="decimal" bind:value={draft.lineHeight} aria-invalid={invalid} aria-describedby={describedby} />
        {/snippet}
      </FormField>
    </div>
  </fieldset>

  <details class="advanced" open={advancedOpen || advancedErrors} ontoggle={(e) => !advancedErrors && (advancedOpen = e.currentTarget.open)}>
    <summary onclick={(e) => advancedErrors && e.preventDefault()}><h2>Advanced</h2><span class="muted">Who writes the text, the picture engine, request limits and picture cleanup</span></summary>
  <fieldset disabled={readOnly}>
    <legend><h2>AI for this book</h2></legend>
    <p class="muted note">These start from your global settings. Changing them here only changes this book.</p>
    <div class="grid">
      <FormField
        label="Text is written by"
        id="f-story-writer"
        hint={draft.storyWriter === 'openai'
          ? 'This book’s idea, story and descriptions are sent to OpenAI. Photos and pictures never are.'
          : 'Writes this book’s outline, story and page plan.'}
      >
        {#snippet children({ id, describedby })}
          <Select
            {id}
            bind:value={draft.storyWriter}
            options={STORY_WRITERS.map((w) => ({ value: w.id, label: w.label }))}
            {describedby}
            onchange={() => touched('storyWriter')}
          />
        {/snippet}
      </FormField>
      {#if draft.storyWriter !== 'openai'}
      <FormField label="Story model" id="f-story-model" hint="Writes this book’s outline, story and page plan, on this computer.">
        {#snippet children({ id, describedby })}
          <Select {id} bind:value={draft.textModel} options={storyOptions} {describedby} onchange={() => touched('textModel')} />
        {/snippet}
      </FormField>
      {/if}
      <FormField label="Picture model" id="f-local-engine" hint="Leave empty for the default picture engine.">
        {#snippet children({ id, describedby })}
          <input {id} name="localEngine" class="input" bind:value={draft.localEngine} aria-describedby={describedby} />
        {/snippet}
      </FormField>
      <FormField label="Local quality" id="f-local-quality" hint="Longer takes more time for more detail. Changing it marks local pictures as made with another setting.">
        {#snippet children({ id, describedby })}
          <Select
            {id}
            bind:value={draft.localQuality}
            options={LOCAL_QUALITIES.map((q) => ({ value: q.id, label: q.label }))}
            {describedby}
            onchange={() => touched('localQuality')}
          />
        {/snippet}
      </FormField>
      {#if draft.localQuality === 'custom'}
        <FormField label="Local steps" id="f-local-steps" error={err('generation.local_steps')} hint="The engine is tuned for 4.">
          {#snippet children({ id, invalid, describedby })}
            <input {id} name="localSteps" class="input" inputmode="numeric" bind:value={draft.localSteps} aria-invalid={invalid} aria-describedby={describedby} />
          {/snippet}
        </FormField>
        <FormField label="Local picture size (px)" id="f-local-size" error={err('generation.local_size')} hint="About this many pixels square; 512 to 1536, in steps of 64.">
          {#snippet children({ id, invalid, describedby })}
            <input {id} name="localSize" class="input" inputmode="numeric" bind:value={draft.localSize} aria-invalid={invalid} aria-describedby={describedby} />
          {/snippet}
        </FormField>
        <FormField label="Local reference size (px)" id="f-local-ref-size" error={err('generation.local_ref_size')} hint="How large each character reference is given; 256 to 768. Above 512, at most two characters per picture.">
          {#snippet children({ id, invalid, describedby })}
            <input {id} name="localRefSize" class="input" inputmode="numeric" bind:value={draft.localRefSize} aria-invalid={invalid} aria-describedby={describedby} />
          {/snippet}
        </FormField>
      {/if}
      <FormField label="Versions per character design" id="f-design" error={err('generation.design_versions')}>
        {#snippet children({ id, invalid, describedby })}
          <input {id} name="designVersions" class="input" inputmode="numeric" bind:value={draft.designVersions} aria-invalid={invalid} aria-describedby={describedby} />
        {/snippet}
      </FormField>
      <FormField label="Versions per illustration" id="f-ill" error={err('generation.illustration_versions')}>
        {#snippet children({ id, invalid, describedby })}
          <input {id} name="illustrationVersions" class="input" inputmode="numeric" bind:value={draft.illustrationVersions} aria-invalid={invalid} aria-describedby={describedby} />
        {/snippet}
      </FormField>
      <FormField label="Pilot illustrations" id="f-pilot" error={err('generation.pilot_count')} hint="Made first, to check the look before the rest.">
        {#snippet children({ id, invalid, describedby })}
          <input {id} name="pilotCount" class="input" inputmode="numeric" bind:value={draft.pilotCount} aria-invalid={invalid} aria-describedby={describedby} />
        {/snippet}
      </FormField>
      <FormField label="Request limit per run" id="f-limit" error={err('generation.max_requests_per_run')} hint="A run stops when it has made this many requests.">
        {#snippet children({ id, invalid, describedby })}
          <input {id} name="maxRequests" class="input" inputmode="numeric" bind:value={draft.maxRequests} aria-invalid={invalid} aria-describedby={describedby} />
        {/snippet}
      </FormField>
    </div>
  </fieldset>

  <fieldset disabled={readOnly}>
    <legend><h2>Pictures</h2></legend>
    <p class="muted note">
      Every version of every picture is kept until you clean up. Cleaning up deletes the versions you did not choose; the
      ones you chose, and the ones you could still go back to with Undo, stay.
    </p>
    <button type="button" class="btn" disabled={readOnly || cleaning} onclick={startCleanup}>Clean up unused images…</button>
    {#if cleanupMessage}<p class="cleanup-note" role="status">{cleanupMessage}</p>{/if}
    {#if cleanupError}<p class="reload-error" role="alert">{cleanupError}</p>{/if}
  </fieldset>
  </details>

  <fieldset disabled={readOnly}>
    <legend><h2>Presets</h2></legend>
    <p class="muted note">
      This book keeps its own copy of its format and art style. Changing or deleting the preset never changes it; Update from preset
      takes the preset's current version, after telling you what that would make out of date.
    </p>
    {#each ['format', 'style'] as const as kind (kind)}
      {@const info = presetInfo[kind]}
      {@const mine = kind === 'style' ? saved.style : saved.format}
      <div class="based">
        <p>
          <strong>{kind === 'style' ? 'Art style' : 'Format'}: {mine.name}</strong>
          <span class="muted">based on the preset “{mine.id}”.</span>
          {#if info && !info.exists}
            <span>The preset no longer exists. This book keeps its own copy.</span>
          {:else if info && info.differs}
            <span class="changed">The preset has changed since this book took its copy.</span>
          {:else if info}
            <span>This book matches its preset.</span>
          {/if}
        </p>
        <button
          type="button"
          class="btn small"
          aria-label="Update {PRESET_WORDS[kind]} from preset"
          disabled={readOnly || presetWorking || !info || !info.exists || !info.differs}
          onclick={() => startPresetUpdate(kind)}
        >
          Update from preset
        </button>
      </div>
    {/each}
    {#if presetError}<p class="reload-error" role="alert">{presetError}</p>{/if}
  </fieldset>
  <StepFooter status="Changes are saved as you make them." primary={continueTo(bookId, 'settings')} />
</form>

{#if presetAsk}
  {@const asked = presetAsk}
  {#if asked.blocked}
    <ConfirmDialog
      title="This book cannot take that {PRESET_WORDS[asked.kind]}"
      message={asked.blocked}
      dismissId="close"
      onchoose={confirmPresetUpdate}
      choices={[{ id: 'close', label: 'Close' }]}
    />
  {:else}
    {@const count = staleCount(asked)}
    <ConfirmDialog
      title="Update the {PRESET_WORDS[asked.kind]} from its preset?"
      message={presetMoved
        ? `The preset changed while you were looking, so this is what “${asked.preset_name}” would do now. Nothing is deleted.`
        : `The book takes “${asked.preset_name}” as it is now. Nothing is deleted.`}
      dismissId="keep"
      onchoose={confirmPresetUpdate}
      choices={[
        { id: 'keep', label: 'Keep this book as it is' },
        { id: 'update', label: count === 0 ? 'Update' : `Update and mark ${count} ${count === 1 ? 'item' : 'items'} out of date`, kind: 'primary' },
      ]}
    >
      <div class="preset-ask">
        {#if asked.changes.length > 0}<p>Changes: {changeList(asked.changes)}.</p>{/if}
        {#if count === 0}
          <p>Nothing will go out of date.</p>
        {:else}
          <p>These will be marked out of date, so you can make them again or keep them as they are:</p>
          <ul>
            {#each asked.stale.characters as c (c.id)}<li>{c.name} (character references)</li>{/each}
            {#each asked.stale.places as p (p.id)}<li>{p.name} (look of a place or thing)</li>{/each}
            {#each asked.stale.illustrations as i (i.id)}<li>{i.name} (picture)</li>{/each}
          </ul>
        {/if}
      </div>
    </ConfirmDialog>
  {/if}
{/if}

{#if cleanupAsk}
  <ConfirmDialog
    title="Delete {plural(cleanupAsk.count)}?"
    message="They take up {sizeOf(cleanupAsk.bytes)}. Chosen pictures, pictures you could still go back to with Undo, approved character references and pictures still being made are never deleted. This cannot be undone."
    dismissId="keep"
    onchoose={confirmCleanup}
    choices={[
      { id: 'keep', label: 'Keep them' },
      { id: 'delete', label: `Delete ${cleanupAsk.count} ${cleanupAsk.count === 1 ? 'picture' : 'pictures'}`, kind: 'danger' },
    ]}
  />
{/if}

<style>
  .settings {
    display: grid;
    gap: 1.5rem;
  }
  .advanced {
    border: 1px solid var(--border);
    border-radius: var(--radius-l);
    background: var(--surface);
    padding: 0.4rem 1.25rem;
    display: grid;
  }
  .advanced[open] {
    gap: 1rem;
    padding-bottom: 1.25rem;
  }
  .advanced summary {
    cursor: pointer;
    display: flex;
    align-items: baseline;
    gap: 0.75rem;
    padding: 0.5rem 0;
  }
  .advanced summary h2 {
    display: inline;
  }
  .advanced summary::before {
    content: '▸';
    color: var(--text-muted);
  }
  .advanced[open] summary::before {
    content: '▾';
  }
  .advanced > fieldset {
    margin-top: 1rem;
  }
  .field {
    display: grid;
    gap: 0.3rem;
    align-content: start;
  }
  .field-label {
    font-weight: 600;
    font-size: 0.9rem;
  }
  .readonly {
    margin: 0;
    padding: 0.5rem 0;
    font-weight: 600;
  }
  .hint {
    color: var(--text-muted);
    font-size: 0.85rem;
    margin: 0;
  }
  fieldset {
    border: 1px solid var(--border);
    border-radius: var(--radius-l);
    background: var(--surface);
    padding: 1rem 1.25rem 1.25rem;
    margin: 0;
    min-inline-size: 0;
  }
  legend {
    padding: 0 0.4rem;
  }
  .note {
    margin-bottom: 0.9rem;
    font-size: 0.9rem;
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(17rem, 1fr));
    gap: 1rem 1.25rem;
  }
  .reload-error {
    color: var(--tone-bad-fg);
    margin-top: 0.4rem;
  }
  .cleanup-note {
    margin: 0.7rem 0 0;
  }
  .based {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 1rem;
    padding: 0.5rem 0;
    border-top: 1px solid var(--border);
  }
  .based p {
    margin: 0;
    display: flex;
    flex-wrap: wrap;
    gap: 0.2rem 0.6rem;
  }
  .changed {
    color: var(--tone-attention-fg);
    font-weight: 600;
  }
  .preset-ask {
    display: grid;
    gap: 0.4rem;
  }
  .preset-ask p,
  .preset-ask ul {
    margin: 0;
  }
  .ages {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 0.75rem;
  }
</style>
