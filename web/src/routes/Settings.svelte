<script lang="ts">
  import { onDestroy, onMount } from 'svelte'
  import ConfirmDialog from '../components/ConfirmDialog.svelte'
  import FolderInput from '../components/FolderInput.svelte'
  import FormField from '../components/FormField.svelte'
  import LanguageSelect from '../components/LanguageSelect.svelte'
  import LocalAiSection from '../components/LocalAiSection.svelte'
  import LocalEngineSection from '../components/LocalEngineSection.svelte'
  import PresetsSection from '../components/PresetsSection.svelte'
  import SaveState from '../components/SaveState.svelte'
  import SecretsSection from '../components/SecretsSection.svelte'
  import Select from '../components/Select.svelte'
  import { api, ApiError } from '../lib/api'
  import { createAutosave } from '../lib/autosave'
  import { FIELDS, changes, toDraft, validate, type Prefs } from '../lib/prefsForm'
  import { IMAGE_PROVIDERS, LOCAL_QUALITIES, QUALITIES, TEXT_PROVIDERS } from '../lib/providers'
  import type { FormatPresetInfo, StylePresetInfo } from '../lib/types'
  import { errorFor, type Errors } from '../lib/validate'

  // `section`: the part of Settings to open at ("local-ai": the Local AI engine, where the story
  // model is installed; the Story step leads there).
  let { section = null }: { section?: string | null } = $props()

  let saved: Prefs | null = $state(null)
  let draft: Record<string, string> = $state({})
  let serverErrors: Errors = $state({})
  let loadError: string | null = $state(null)
  let formats: FormatPresetInfo[] = $state([])
  let styles: StylePresetInfo[] = $state([])

  const clientErrors = $derived(saved ? validate(draft) : {})
  const errors = $derived({ ...serverErrors, ...clientErrors })
  const known = new Set(FIELDS.map((f) => f.key))
  const unplaced = $derived(Object.entries(serverErrors).filter(([k]) => !known.has(k.split('.')[0])))

  const autosave = createAutosave(async () => {
    if (!saved) return
    const problems = { ...validate(draft), ...serverErrors }
    const send = changes(saved, draft, problems)
    if (Object.keys(send).length > 0) {
      try {
        saved = await api.put<Prefs>('/settings', send)
        serverErrors = {}
      } catch (e) {
        if (e instanceof ApiError && e.status === 422) {
          serverErrors = e.fields ?? {}
          return false
        }
        throw e
      }
    }
    return Object.keys(problems).length === 0
  })
  const saveState = autosave.state
  const saveError = autosave.error

  onMount(async () => {
    try {
      const [prefs, presets] = await Promise.all([
        api.get<Prefs>('/settings'),
        api.get<{ formats: FormatPresetInfo[]; styles: StylePresetInfo[] }>('/presets'),
      ])
      saved = prefs
      draft = toDraft(prefs)
      formats = presets.formats
      styles = presets.styles
    } catch (e) {
      loadError = e instanceof Error ? e.message : 'Could not load the settings.'
    }
  })

  onDestroy(() => {
    void autosave.flush()
    autosave.destroy()
  })

  function edited(event: Event): void {
    touched((event.target as HTMLElement).getAttribute('name'))
  }

  /** A field was edited: a refusal the server gave for it is cleared, and the change is saved soon. */
  function touched(name: string | null): void {
    if (name && name in serverErrors) {
      const { [name]: _, ...rest } = serverErrors
      serverErrors = rest
    }
    autosave.schedule()
  }

  const err = (key: string) => errorFor(errors, key) ?? null

  // connection tests
  let testing: Record<string, boolean> = $state({})
  let results: Record<string, { ok: boolean; message: string }> = $state({})
  async function test(which: 'text' | 'images'): Promise<void> {
    testing[which] = true
    delete results[which]
    try {
      await autosave.flush() // test what is on screen
      results[which] = await api.post<{ ok: boolean; message: string }>(`/settings/test-${which}`)
    } catch (e) {
      results[which] = { ok: false, message: e instanceof Error ? e.message : 'The test could not run.' }
    } finally {
      testing[which] = false
    }
  }

  // cache
  let clearing = $state(false)
  let cacheNote: { ok: boolean; message: string } | null = $state(null)
  let withModels = $state(false)
  async function clearCache(): Promise<void> {
    clearing = false
    try {
      const answer = await api.post<{ removed: number }>('/settings/clear-cache', { models: withModels })
      cacheNote = {
        ok: true,
        message: answer.removed === 0 ? 'The cache was already empty.' : 'The cache was cleared. Your books were not touched.',
      }
    } catch (e) {
      cacheNote = { ok: false, message: e instanceof Error ? e.message : 'Could not clear the cache.' }
    }
  }
</script>

<section class="settings step-column">
  <header>
    <div>
      <h1>Settings</h1>
      <p class="muted">These apply to new books. A book keeps its own copy of what it uses.</p>
    </div>
    <SaveState state={$saveState} message={$saveError} />
  </header>

  {#if loadError}
    <div class="banner error" role="alert">{loadError}</div>
  {:else if !saved}
    <p class="muted" role="status">Loading…</p>
  {:else}
    {#each unplaced as [key, message] (key)}
      <div class="banner error" role="alert">{key || 'Settings'}: {message}</div>
    {/each}

    <form oninput={edited} onchange={edited} onsubmit={(e) => e.preventDefault()} novalidate>
      <section class="card section" aria-labelledby="text-title">
        <h2 id="text-title">Text AI</h2>
        <div class="grid">
          <FormField label="Text provider" id="s-text-provider">
            {#snippet children({ id })}
              <Select
                {id}
                bind:value={draft.text_provider}
                options={[{ value: '', label: 'Default (local)' }, ...TEXT_PROVIDERS.map((p) => ({ value: p.id, label: p.label }))]}
                onchange={() => touched('text_provider')}
              />
            {/snippet}
          </FormField>
          <FormField label="Text model" id="s-text-model" hint="Leave empty to use the provider’s default.">
            {#snippet children({ id, describedby })}
              <input {id} name="text_model" class="input" bind:value={draft.text_model} aria-describedby={describedby} />
            {/snippet}
          </FormField>
        </div>
        <div class="test">
          <button type="button" class="btn" disabled={testing.text} onclick={() => test('text')}>Test connection</button>
          {#if results.text}<span class:ok={results.text.ok} class:bad={!results.text.ok} role="status">{results.text.message}</span>{/if}
        </div>
      </section>

      <section class="card section" aria-labelledby="image-title">
        <h2 id="image-title">Image AI</h2>
        <div class="grid">
          <FormField label="Image provider" id="s-image-provider" error={err('image_provider')}>
            {#snippet children({ id, invalid })}
              <Select
                {id}
                bind:value={draft.image_provider}
                options={IMAGE_PROVIDERS.map((p) => ({ value: p.id, label: p.label }))}
                {invalid}
                onchange={() => touched('image_provider')}
              />
            {/snippet}
          </FormField>
          <FormField label="OpenAI image model" id="s-openai-model" error={err('openai_model')}>
            {#snippet children({ id, invalid, describedby })}
              <input {id} name="openai_model" class="input" bind:value={draft.openai_model} aria-invalid={invalid} aria-describedby={describedby} />
            {/snippet}
          </FormField>
          <FormField label="Image quality" id="s-quality" error={err('openai_quality')}>
            {#snippet children({ id, invalid })}
              <Select
                {id}
                bind:value={draft.openai_quality}
                options={QUALITIES.map((q) => ({ value: q.id, label: q.label }))}
                {invalid}
                onchange={() => touched('openai_quality')}
              />
            {/snippet}
          </FormField>
          <FormField label="Local engine" id="s-local" hint="Only used with the local GPU provider.">
            {#snippet children({ id, describedby })}
              <input {id} name="local_engine" class="input" bind:value={draft.local_engine} aria-describedby={describedby} />
            {/snippet}
          </FormField>
          <FormField label="Local quality" id="s-local-quality" error={err('local_quality')} hint="Longer takes more time for more detail. Local GPU only.">
            {#snippet children({ id, invalid, describedby })}
              <Select
                {id}
                bind:value={draft.local_quality}
                options={LOCAL_QUALITIES.map((q) => ({ value: q.id, label: q.label }))}
                {invalid}
                {describedby}
                onchange={() => touched('local_quality')}
              />
            {/snippet}
          </FormField>
          {#if draft.local_quality === 'custom'}
            <FormField label="Local steps" id="s-local-steps" error={err('local_steps')} hint="The engine is tuned for 4.">
              {#snippet children({ id, invalid, describedby })}
                <input {id} name="local_steps" class="input" inputmode="numeric" bind:value={draft.local_steps} aria-invalid={invalid} aria-describedby={describedby} />
              {/snippet}
            </FormField>
            <FormField label="Local picture size (px)" id="s-local-size" error={err('local_size')} hint="About this many pixels square; 512 to 1536, in steps of 64.">
              {#snippet children({ id, invalid, describedby })}
                <input {id} name="local_size" class="input" inputmode="numeric" bind:value={draft.local_size} aria-invalid={invalid} aria-describedby={describedby} />
              {/snippet}
            </FormField>
            <FormField label="Local reference size (px)" id="s-local-ref-size" error={err('local_ref_size')} hint="How large each character reference is given; 256 to 768. Above 512, at most two characters per picture.">
              {#snippet children({ id, invalid, describedby })}
                <input {id} name="local_ref_size" class="input" inputmode="numeric" bind:value={draft.local_ref_size} aria-invalid={invalid} aria-describedby={describedby} />
              {/snippet}
            </FormField>
          {/if}
          <FormField label="Versions per illustration" id="s-ill" error={err('illustration_versions')}>
            {#snippet children({ id, invalid, describedby })}
              <input {id} name="illustration_versions" class="input" inputmode="numeric" bind:value={draft.illustration_versions} aria-invalid={invalid} aria-describedby={describedby} />
            {/snippet}
          </FormField>
          <FormField label="Versions per character design" id="s-design" error={err('design_versions')}>
            {#snippet children({ id, invalid, describedby })}
              <input {id} name="design_versions" class="input" inputmode="numeric" bind:value={draft.design_versions} aria-invalid={invalid} aria-describedby={describedby} />
            {/snippet}
          </FormField>
          <FormField label="Pilot illustrations" id="s-pilot" error={err('pilot_count')} hint="Made first, to check the look before the rest.">
            {#snippet children({ id, invalid, describedby })}
              <input {id} name="pilot_count" class="input" inputmode="numeric" bind:value={draft.pilot_count} aria-invalid={invalid} aria-describedby={describedby} />
            {/snippet}
          </FormField>
          <FormField label="Request limit per run" id="s-limit" error={err('max_requests_per_run')} hint="A run stops when it has made this many requests.">
            {#snippet children({ id, invalid, describedby })}
              <input {id} name="max_requests_per_run" class="input" inputmode="numeric" bind:value={draft.max_requests_per_run} aria-invalid={invalid} aria-describedby={describedby} />
            {/snippet}
          </FormField>
        </div>
        <div class="test">
          <button type="button" class="btn" disabled={testing.images} onclick={() => test('images')}>Test connection</button>
          {#if results.images}<span class:ok={results.images.ok} class:bad={!results.images.ok} role="status">{results.images.message}</span>{/if}
        </div>
        <LocalEngineSection auto={saved.image_provider === 'local'} />
      </section>

      <LocalAiSection
        checkPictures={saved.check_pictures !== false}
        storyModel={typeof saved.story_model === 'string' ? saved.story_model : ''}
        focusOnLoad={section === 'local-ai'}
      />

      <SecretsSection />

      <section class="card section" aria-labelledby="defaults-title">
        <h2 id="defaults-title">Defaults for new books</h2>
        <div class="grid">
          <FormField label="Format" id="s-format" error={err('default_format')}>
            {#snippet children({ id, invalid })}
              <Select
                {id}
                bind:value={draft.default_format}
                options={formats.map((f) => ({ value: f.id, label: f.name }))}
                {invalid}
                onchange={() => touched('default_format')}
              />
            {/snippet}
          </FormField>
          <FormField label="Art style" id="s-style" error={err('default_style')}>
            {#snippet children({ id, invalid })}
              <Select
                {id}
                bind:value={draft.default_style}
                options={styles.map((s) => ({ value: s.id, label: s.name }))}
                {invalid}
                onchange={() => touched('default_style')}
              />
            {/snippet}
          </FormField>
          <FormField label="Language" id="s-language" error={err('default_language')} hint="The language new books start with.">
            {#snippet children({ id, invalid, describedby })}
              <LanguageSelect {id} bind:value={draft.default_language} {invalid} {describedby} onchange={() => touched('default_language')} />
            {/snippet}
          </FormField>
          <FormField label="Audience" id="s-audience">
            {#snippet children({ id })}
              <input {id} name="default_audience" class="input" bind:value={draft.default_audience} />
            {/snippet}
          </FormField>
          <FormField label="Number of story pages" id="s-pages" error={err('default_content_pages')}>
            {#snippet children({ id, invalid, describedby })}
              <input {id} name="default_content_pages" class="input" inputmode="numeric" bind:value={draft.default_content_pages} aria-invalid={invalid} aria-describedby={describedby} />
            {/snippet}
          </FormField>
        </div>
      </section>

      <section class="card section" aria-labelledby="storage-title">
        <h2 id="storage-title">Storage</h2>
        <div class="grid">
          <FormField label="New books are created in" id="s-books-dir" error={err('books_dir')}>
            {#snippet children({ id, invalid, describedby })}
              <FolderInput {id} name="books_dir" bind:value={draft.books_dir} {invalid} {describedby} />
            {/snippet}
          </FormField>
          <FormField label="Cache folder" id="s-cache-dir" error={err('cache_dir')} hint="Thumbnails and downloaded models live here. Books never do.">
            {#snippet children({ id, invalid, describedby })}
              <FolderInput {id} name="cache_dir" bind:value={draft.cache_dir} {invalid} {describedby} />
            {/snippet}
          </FormField>
        </div>
        <div class="test">
          <button type="button" class="btn" onclick={() => ((clearing = true), (cacheNote = null))}>Clear cache…</button>
          {#if cacheNote}<span class:ok={cacheNote.ok} class:bad={!cacheNote.ok} role="status">{cacheNote.message}</span>{/if}
        </div>
      </section>
    </form>

    <PresetsSection />
  {/if}
</section>

{#if clearing}
  <ConfirmDialog
    title="Clear the cache?"
    message="Thumbnails are made again when needed. Your books are never touched."
    dismissId="no"
    onchoose={(id) => (id === 'yes' ? clearCache() : (clearing = false))}
    choices={[
      { id: 'no', label: 'Keep it' },
      { id: 'yes', label: 'Clear cache', kind: 'danger' },
    ]}
  >
    <label class="check"><input type="checkbox" bind:checked={withModels} /> Also delete downloaded local models (large downloads)</label>
  </ConfirmDialog>
{/if}

<style>
  .settings {
    padding: 2rem 2rem 3rem;
    display: grid;
    gap: 1.25rem;
  }
  header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 1rem;
  }
  form {
    display: grid;
    gap: 1.25rem;
  }
  .section {
    padding: 1.25rem;
    display: grid;
    gap: 0.9rem;
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(16rem, 1fr));
    gap: 1rem 1.25rem;
  }
  .test {
    display: flex;
    align-items: center;
    gap: 0.9rem;
    flex-wrap: wrap;
  }
  .ok {
    color: var(--done);
  }
  .bad {
    color: var(--danger);
  }
  .check {
    display: flex;
    gap: 0.5rem;
    align-items: center;
  }
</style>
