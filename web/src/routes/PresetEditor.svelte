<script lang="ts">
  import { onMount, untrack } from 'svelte'
  import ConfirmDialog from '../components/ConfirmDialog.svelte'
  import FieldError from '../components/FieldError.svelte'
  import FormField from '../components/FormField.svelte'
  import Select from '../components/Select.svelte'
  import { api, ApiError } from '../lib/api'
  import {
    COMIC_TEMPLATES,
    PICTURE_BOOK_TEMPLATES,
    buildFormat,
    buildStyle,
    toFormatDraft,
    toStyleDraft,
    validateFormat,
    validateStyle,
    type FormatDraft,
    type StyleDraft,
  } from '../lib/presetForm'
  import { FONTS } from '../lib/providers'
  import { TEMPLATE_NAMES } from '../lib/templates'
  import type { FormatPresetInfo, PresetKind, StylePresetInfo } from '../lib/types'
  import { errorFor, type Errors } from '../lib/validate'

  type Preset = (FormatPresetInfo | StylePresetInfo) & Record<string, unknown>
  interface Row {
    kind: PresetKind
    preset: Preset
  }

  let rows: Row[] = $state([])
  let loadError: string | null = $state(null)
  let error: string | null = $state(null)
  let selected = $state<{ kind: PresetKind; id: string } | null>(null)
  let askDelete = $state(false)
  let busy = $state(false)
  let saved = $state(false)

  let styleDraft: StyleDraft | null = $state(null)
  let formatDraft: FormatDraft | null = $state(null)
  let clientErrors: Errors = $state({})
  let serverErrors: Errors = $state({})
  const errors = $derived({ ...serverErrors, ...clientErrors })
  const err = (key: string) => errorFor(errors, key) ?? null
  /** A built-in preset is read-only: its values are shown as plain text, not as disabled controls. */
  const ro = (value: string): string | undefined => (readOnly ? value : undefined)

  const row = $derived(rows.find((r) => r.kind === selected?.kind && r.preset.id === selected?.id) ?? null)
  const readOnly = $derived(row ? !row.preset.user : true)

  async function load(): Promise<void> {
    try {
      const answer = await api.get<{ styles: Preset[]; formats: Preset[] }>('/presets')
      rows = [
        ...answer.formats.map((preset) => ({ kind: 'format' as const, preset })),
        ...answer.styles.map((preset) => ({ kind: 'style' as const, preset })),
      ]
      loadError = null
    } catch (e) {
      loadError = e instanceof Error ? e.message : 'Could not load the presets.'
    }
  }
  onMount(load)

  // What is on screen follows the chosen preset; nothing is kept from the one before. Saving
  // changes the row but not the choice, so what was typed stays.
  const choice = $derived(selected ? `${selected.kind}/${selected.id}` : '')
  $effect(() => {
    choice
    untrack(() => {
      const current = row
      clientErrors = {}
      serverErrors = {}
      saved = false
      error = null
      styleDraft = current?.kind === 'style' ? toStyleDraft(current.preset) : null
      formatDraft = current?.kind === 'format' ? toFormatDraft(current.preset) : null
    })
  })

  function choose(next: Row): void {
    selected = { kind: next.kind, id: next.preset.id }
  }

  async function duplicate(): Promise<void> {
    if (!row) return
    const source = row
    try {
      busy = true
      error = null
      const copy = await api.post<Preset>(`/presets/${source.kind}/${source.preset.id}/duplicate`)
      rows = [...rows.filter((r) => !(r.kind === source.kind && r.preset.id === copy.id)), { kind: source.kind, preset: copy }]
      selected = { kind: source.kind, id: copy.id }
    } catch (e) {
      error = e instanceof Error ? e.message : 'Could not duplicate the preset.'
    } finally {
      busy = false
    }
  }

  function check(): { kind: PresetKind; body: Record<string, unknown> } | null {
    if (!row) return null
    if (row.kind === 'style' && styleDraft) {
      clientErrors = validateStyle(styleDraft)
      return Object.keys(clientErrors).length ? null : { kind: 'style', body: buildStyle(row.preset, styleDraft) }
    }
    if (row.kind === 'format' && formatDraft) {
      clientErrors = validateFormat(formatDraft)
      return Object.keys(clientErrors).length ? null : { kind: 'format', body: buildFormat(row.preset, formatDraft) }
    }
    return null
  }

  async function save(): Promise<void> {
    if (!row) return
    serverErrors = {}
    saved = false
    error = null
    const ready = check()
    if (!ready) return
    const current = row
    try {
      busy = true
      await api.put(`/presets/${ready.kind}/${current.preset.id}`, ready.body)
      rows = rows.map((r) => (r === current ? { kind: r.kind, preset: { ...r.preset, ...ready.body } as Preset } : r))
      saved = true
    } catch (e) {
      if (e instanceof ApiError && e.status === 422 && e.fields) serverErrors = e.fields
      else error = e instanceof Error ? e.message : 'Could not save the preset.'
    } finally {
      busy = false
    }
  }

  async function remove(): Promise<void> {
    askDelete = false
    if (!row) return
    const gone = row
    try {
      busy = true
      error = null
      await api.del(`/presets/${gone.kind}/${gone.preset.id}`)
      if (gone.preset.builtin) {
        await load() // the built-in shows again
      } else {
        rows = rows.filter((r) => r !== gone)
        selected = null
      }
    } catch (e) {
      error = e instanceof Error ? e.message : 'Could not delete the preset.'
    } finally {
      busy = false
    }
  }

  async function openFolder(): Promise<void> {
    try {
      error = null
      await api.post('/presets/open-folder')
    } catch (e) {
      error = e instanceof Error ? e.message : 'Could not open the folder.'
    }
  }

  // --------------------------------------------------------------------- format helpers

  const templatesFor = (kind: 'picture_book' | 'comic') => (kind === 'comic' ? COMIC_TEMPLATES : PICTURE_BOOK_TEMPLATES)

  function kindChanged(): void {
    if (!formatDraft) return
    formatDraft.templates = [...templatesFor(formatDraft.kind)]
  }

  function toggleTemplate(template: string, on: boolean): void {
    if (!formatDraft) return
    const wanted = new Set(formatDraft.templates)
    if (on) wanted.add(template)
    else wanted.delete(template)
    formatDraft.templates = templatesFor(formatDraft.kind).filter((t) => wanted.has(t))
  }

  function addSize(): void {
    formatDraft?.sizes.push({ name: '', width: '210', height: '297' })
  }

  function removeSize(index: number): void {
    if (!formatDraft) return
    const [gone] = formatDraft.sizes.splice(index, 1)
    if (gone && formatDraft.defaultPageSize === gone.name.trim()) formatDraft.defaultPageSize = formatDraft.sizes[0]?.name.trim() ?? ''
  }

  const FRONT: { key: keyof FormatDraft['front']; label: string }[] = [
    { key: 'cover', label: 'Cover' },
    { key: 'title_page', label: 'Title page' },
    { key: 'dedication', label: 'Dedication page' },
    { key: 'end_page', label: 'End page' },
    { key: 'back_cover', label: 'Back cover' },
  ]

  const known = $derived(
    new Set([
      'name', 'description', 'prompt', 'avoid', 'palette', 'openai_prompt',
      'local.repo', 'local.file', 'local.revision', 'local.weight', 'local.trigger',
      'bleed_mm', 'safe_margin_mm', 'page_sizes', 'default_page_size', 'templates',
      'typography.body_pt', 'typography.min_pt', 'typography.line_height',
      'comic.panels_max', 'comic.gutter_mm',
    ]),
  )
  // what the server refused that no field here displays must still be seen
  const unplaced = $derived(Object.entries(errors).filter(([key]) => !known.has(key)))
</script>

<section class="presets">
  <header>
    <div>
      <h1>Presets</h1>
      <p class="muted">
        Formats and art styles to start books from. A book keeps its own copy: changing or deleting a preset never changes a book
        that already uses it, until you choose <em>Update from preset</em> in that book's settings.
      </p>
    </div>
    <button type="button" class="btn" onclick={openFolder}>Open presets folder</button>
  </header>

  {#if loadError}<div class="banner error" role="alert">{loadError}</div>{/if}

  <div class="layout">
    <nav aria-label="Choose a preset">
      <ul aria-label="Presets">
        {#each rows as r (r.kind + r.preset.id)}
          <li>
            <button type="button" class="item" aria-current={row === r ? 'true' : undefined} onclick={() => choose(r)}>
              <span class="kind">{r.kind === 'format' ? 'Format' : 'Style'}</span>
              <span class="name">{r.preset.name}</span>
              {#if r.preset.user}
                <span class="badge">{r.preset.builtin ? 'Your version' : 'Yours'}</span>
              {:else}
                <span class="badge">Built in</span>
              {/if}
            </button>
          </li>
        {/each}
      </ul>
    </nav>

    <div class="editor">
      {#if !row}
        <p class="muted">Choose a preset to look at it. Duplicate one to make your own.</p>
      {:else}
        <div class="bar">
          <h2>{row.preset.name}</h2>
          <span class="grow"></span>
          <button type="button" class="btn" disabled={busy} onclick={duplicate}>Duplicate</button>
          {#if row.preset.user}
            <button type="button" class="btn danger" disabled={busy} onclick={() => (askDelete = true)}>
              {row.preset.builtin ? 'Restore built-in' : 'Delete'}
            </button>
          {/if}
        </div>
        {#if !row.preset.user}
          <p class="banner" role="note">Built-in presets can be duplicated, not edited</p>
        {/if}
        {#if error}<div class="banner error" role="alert">{error}</div>{/if}
        {#each unplaced as [key, message] (key)}
          <div class="banner error" role="alert">{key}: {message}</div>
        {/each}

        <form onsubmit={(e) => { e.preventDefault(); void save() }} novalidate>
          {#if styleDraft}
            <fieldset disabled={readOnly || busy}>
              <legend><h3>Art style</h3></legend>
              <div class="sample">
                {#if (row.preset as StylePresetInfo).sample_url}
                  <img src={(row.preset as StylePresetInfo).sample_url} alt="A sample drawn in this style" />
                {:else}
                  <p class="muted">No sample picture yet; the palette is shown instead.</p>
                  <div class="swatches" aria-hidden="true">
                    {#each (row.preset as StylePresetInfo).palette as colour}<span style:background={colour}></span>{/each}
                  </div>
                {/if}
              </div>
              <div class="grid">
                <FormField label="Name" id="p-name" error={err('name')} plain={ro(styleDraft!.name)}>
                  {#snippet children({ id, invalid, describedby })}
                    <input {id} class="input" bind:value={styleDraft!.name} aria-invalid={invalid} aria-describedby={describedby} />
                  {/snippet}
                </FormField>
                <FormField label="Description" id="p-desc" error={err('description')} plain={ro(styleDraft!.description)}>
                  {#snippet children({ id, invalid, describedby })}
                    <textarea {id} class="textarea" rows="2" bind:value={styleDraft!.description} aria-invalid={invalid} aria-describedby={describedby}></textarea>
                  {/snippet}
                </FormField>
                <FormField label="Art style prompt" id="p-prompt" error={err('prompt')} hint="How the pictures should look. Every picture is made from it." plain={ro(styleDraft!.prompt)}>
                  {#snippet children({ id, invalid, describedby })}
                    <textarea {id} class="textarea" rows="4" bind:value={styleDraft!.prompt} aria-invalid={invalid} aria-describedby={describedby}></textarea>
                  {/snippet}
                </FormField>
                <FormField label="Avoid" id="p-avoid" error={err('avoid')} hint="What the pictures must not look like, separated by commas." plain={ro(styleDraft!.avoid)}>
                  {#snippet children({ id, invalid, describedby })}
                    <input {id} class="input" bind:value={styleDraft!.avoid} aria-invalid={invalid} aria-describedby={describedby} />
                  {/snippet}
                </FormField>
                <FormField label="Palette" id="p-palette" error={err('palette')} hint="Colours like #d9a066, separated by commas. Shown when there is no sample picture." plain={ro(styleDraft!.palette)}>
                  {#snippet children({ id, invalid, describedby })}
                    <input {id} class="input" bind:value={styleDraft!.palette} aria-invalid={invalid} aria-describedby={describedby} />
                  {/snippet}
                </FormField>
                <FormField label="Extra wording for OpenAI" id="p-openai" hint="Added to the prompt when OpenAI makes the pictures. Optional." plain={ro(styleDraft!.openai_prompt)}>
                  {#snippet children({ id, describedby })}
                    <textarea {id} class="textarea" rows="2" bind:value={styleDraft!.openai_prompt} aria-describedby={describedby}></textarea>
                  {/snippet}
                </FormField>
              </div>
              <fieldset class="lora" disabled={readOnly || busy}>
                <legend><h4>Local engine style (LoRA), optional</h4></legend>
                <p class="muted">
                  A LoRA changes how the local engine draws. It must be a .safetensors file from a Hugging Face repo, pinned to a full commit id, so that it cannot change under a book.
                </p>
                <div class="grid">
                  <FormField label="LoRA repository" id="p-lora-repo" error={err('local.repo')} hint="For example someone/storybook-lora." plain={ro(styleDraft!.repo)}>
                    {#snippet children({ id, invalid, describedby })}
                      <input {id} class="input" bind:value={styleDraft!.repo} aria-invalid={invalid} aria-describedby={describedby} />
                    {/snippet}
                  </FormField>
                  <FormField label="LoRA file" id="p-lora-file" error={err('local.file')} hint="The .safetensors file inside the repo." plain={ro(styleDraft!.file)}>
                    {#snippet children({ id, invalid, describedby })}
                      <input {id} class="input" bind:value={styleDraft!.file} aria-invalid={invalid} aria-describedby={describedby} />
                    {/snippet}
                  </FormField>
                  <FormField label="LoRA revision" id="p-lora-revision" error={err('local.revision')} hint="The full 40-character commit id." plain={ro(styleDraft!.revision)}>
                    {#snippet children({ id, invalid, describedby })}
                      <input {id} class="input" bind:value={styleDraft!.revision} aria-invalid={invalid} aria-describedby={describedby} />
                    {/snippet}
                  </FormField>
                  <FormField label="LoRA weight" id="p-lora-weight" error={err('local.weight')} hint="How strongly it applies. 1 is full strength." plain={ro(styleDraft!.weight)}>
                    {#snippet children({ id, invalid, describedby })}
                      <input {id} class="input" inputmode="decimal" bind:value={styleDraft!.weight} aria-invalid={invalid} aria-describedby={describedby} />
                    {/snippet}
                  </FormField>
                  <FormField label="LoRA trigger word" id="p-lora-trigger" hint="A word the LoRA needs in the prompt, if it names one." plain={ro(styleDraft!.trigger)}>
                    {#snippet children({ id, describedby })}
                      <input {id} class="input" bind:value={styleDraft!.trigger} aria-describedby={describedby} />
                    {/snippet}
                  </FormField>
                </div>
              </fieldset>
            </fieldset>
          {:else if formatDraft}
            <fieldset disabled={readOnly || busy}>
              <legend><h3>Format</h3></legend>
              <div class="grid">
                <FormField label="Name" id="p-name" error={err('name')} plain={ro(formatDraft!.name)}>
                  {#snippet children({ id, invalid, describedby })}
                    <input {id} class="input" bind:value={formatDraft!.name} aria-invalid={invalid} aria-describedby={describedby} />
                  {/snippet}
                </FormField>
                <FormField label="Description" id="p-desc" plain={ro(formatDraft!.description)}>
                  {#snippet children({ id })}
                    <textarea {id} class="textarea" rows="2" bind:value={formatDraft!.description}></textarea>
                  {/snippet}
                </FormField>
                <FormField label="Kind" id="p-kind" plain={ro(formatDraft!.kind === 'comic' ? 'Comic' : 'Picture book')}>
                  {#snippet children({ id })}
                    <Select
                      {id}
                      value={formatDraft!.kind}
                      options={[
                        { value: 'picture_book', label: 'Picture book' },
                        { value: 'comic', label: 'Comic' },
                      ]}
                      onchange={(kind) => {
                        formatDraft!.kind = kind as 'picture_book' | 'comic'
                        kindChanged()
                      }}
                    />
                  {/snippet}
                </FormField>
                <FormField label="Bleed (mm)" id="p-bleed" error={err('bleed_mm')} hint="Picture that runs past the trim, for printing." plain={ro(formatDraft!.bleed)}>
                  {#snippet children({ id, invalid, describedby })}
                    <input {id} class="input" inputmode="decimal" bind:value={formatDraft!.bleed} aria-invalid={invalid} aria-describedby={describedby} />
                  {/snippet}
                </FormField>
                <FormField label="Safe margin (mm)" id="p-safe" error={err('safe_margin_mm')} hint="Text stays this far from the trim." plain={ro(formatDraft!.safe)}>
                  {#snippet children({ id, invalid, describedby })}
                    <input {id} class="input" inputmode="decimal" bind:value={formatDraft!.safe} aria-invalid={invalid} aria-describedby={describedby} />
                  {/snippet}
                </FormField>
              </div>

              <fieldset class="sizes" aria-describedby={err('page_sizes') || err('default_page_size') ? 'sizes-error' : undefined}>
                <legend><h4>Page sizes</h4></legend>
                {#if readOnly}
                  <ul class="plain-sizes" aria-label="Page sizes">
                    {#each formatDraft.sizes as size (size.name)}<li>{size.name}: {size.width} × {size.height} mm</li>{/each}
                  </ul>
                {:else}
                {#each formatDraft.sizes as size, i (i)}
                  <div class="size">
                    <input class="input" aria-label="Page size name {i + 1}" placeholder="Name, e.g. A4" bind:value={size.name} />
                    <input class="input" inputmode="decimal" aria-label="Width (mm) {i + 1}" bind:value={size.width} />
                    <span aria-hidden="true">×</span>
                    <input class="input" inputmode="decimal" aria-label="Height (mm) {i + 1}" bind:value={size.height} />
                    <button type="button" class="btn small quiet" aria-label="Remove page size {i + 1}" onclick={() => removeSize(i)} disabled={formatDraft.sizes.length <= 1}>Remove</button>
                  </div>
                {/each}
                <button type="button" class="btn small" onclick={addSize}>Add a page size</button>
                {/if}
                <FormField label="Default page size" id="p-default-size" error={err('default_page_size')} plain={ro(formatDraft!.defaultPageSize)}>
                  {#snippet children({ id, invalid, describedby })}
                    <Select
                      {id}
                      bind:value={formatDraft!.defaultPageSize}
                      options={formatDraft!.sizes.filter((s) => s.name.trim()).map((s) => ({ value: s.name.trim(), label: s.name.trim() }))}
                      {invalid}
                      {describedby}
                    />
                  {/snippet}
                </FormField>
                <FieldError id="sizes-error" message={err('page_sizes')} />
              </fieldset>

              <fieldset class="templates" aria-describedby={err('templates') ? 'templates-error' : undefined}>
                <legend><h4>Page templates</h4></legend>
                <div class="checks">
                  {#each templatesFor(formatDraft.kind) as template (template)}
                    <label class="check">
                      <input
                        type="checkbox"
                        checked={formatDraft.templates.includes(template)}
                        onchange={(e) => toggleTemplate(template, e.currentTarget.checked)}
                      />
                      {TEMPLATE_NAMES[template] ?? template}
                    </label>
                  {/each}
                </div>
                <FieldError id="templates-error" message={err('templates')} />
              </fieldset>

              <fieldset class="type">
                <legend><h4>Type</h4></legend>
                <div class="grid">
                  <FormField label="Font" id="p-font" plain={ro(FONTS.find((f) => f.id === formatDraft!.font)?.label ?? formatDraft!.font)}>
                    {#snippet children({ id })}
                      <Select {id} bind:value={formatDraft!.font} options={FONTS.map((f) => ({ value: f.id, label: f.label }))} />
                    {/snippet}
                  </FormField>
                  <FormField label="Text size (pt)" id="p-body" error={err('typography.body_pt')} plain={ro(formatDraft!.bodyPt)}>
                    {#snippet children({ id, invalid, describedby })}
                      <input {id} class="input" inputmode="decimal" bind:value={formatDraft!.bodyPt} aria-invalid={invalid} aria-describedby={describedby} />
                    {/snippet}
                  </FormField>
                  <FormField label="Smallest text size (pt)" id="p-min" error={err('typography.min_pt')} hint="Text is never shrunk below this." plain={ro(formatDraft!.minPt)}>
                    {#snippet children({ id, invalid, describedby })}
                      <input {id} class="input" inputmode="decimal" bind:value={formatDraft!.minPt} aria-invalid={invalid} aria-describedby={describedby} />
                    {/snippet}
                  </FormField>
                  <FormField label="Line height" id="p-line" error={err('typography.line_height')} plain={ro(formatDraft!.lineHeight)}>
                    {#snippet children({ id, invalid, describedby })}
                      <input {id} class="input" inputmode="decimal" bind:value={formatDraft!.lineHeight} aria-invalid={invalid} aria-describedby={describedby} />
                    {/snippet}
                  </FormField>
                </div>
              </fieldset>

              {#if formatDraft.kind === 'comic'}
                <fieldset class="comic">
                  <legend><h4>Comic panels</h4></legend>
                  <div class="grid">
                    <FormField label="Fewest panels on a page" id="p-pmin" plain={ro(formatDraft!.panelsMin)}>
                      {#snippet children({ id })}
                        <input {id} class="input" inputmode="numeric" bind:value={formatDraft!.panelsMin} />
                      {/snippet}
                    </FormField>
                    <FormField label="Most panels on a page" id="p-pmax" error={err('comic.panels_max')} plain={ro(formatDraft!.panelsMax)}>
                      {#snippet children({ id, invalid, describedby })}
                        <input {id} class="input" inputmode="numeric" bind:value={formatDraft!.panelsMax} aria-invalid={invalid} aria-describedby={describedby} />
                      {/snippet}
                    </FormField>
                    <FormField label="Gutter (mm)" id="p-gutter" error={err('comic.gutter_mm')} hint="The gap between panels." plain={ro(formatDraft!.gutter)}>
                      {#snippet children({ id, invalid, describedby })}
                        <input {id} class="input" inputmode="decimal" bind:value={formatDraft!.gutter} aria-invalid={invalid} aria-describedby={describedby} />
                      {/snippet}
                    </FormField>
                    <FormField label="Reading direction" id="p-reading" plain={ro(formatDraft!.reading === 'rtl' ? 'Right to left' : 'Left to right')}>
                      {#snippet children({ id })}
                        <Select
                          {id}
                          bind:value={formatDraft!.reading}
                          options={[
                            { value: 'ltr', label: 'Left to right' },
                            { value: 'rtl', label: 'Right to left' },
                          ]}
                        />
                      {/snippet}
                    </FormField>
                  </div>
                </fieldset>
              {/if}

              <fieldset class="front">
                <legend><h4>Pages around the story</h4></legend>
                <div class="checks">
                  {#each FRONT as item (item.key)}
                    <label class="check"><input type="checkbox" bind:checked={formatDraft!.front[item.key]} /> {item.label}</label>
                  {/each}
                </div>
              </fieldset>
            </fieldset>
          {/if}

          {#if row.preset.user}
            <div class="actions">
              <button type="submit" class="btn primary" disabled={busy}>Save changes</button>
              {#if saved}<span role="status" class="muted">Saved.</span>{/if}
            </div>
          {/if}
        </form>
      {/if}
    </div>
  </div>
</section>

{#if askDelete && row}
  <ConfirmDialog
    title={row.preset.builtin ? `Restore the built-in “${row.preset.name}”?` : `Delete “${row.preset.name}”?`}
    message="Books that already use it keep their own copy."
    dismissId="keep"
    onchoose={(id) => (id === 'delete' ? remove() : (askDelete = false))}
    choices={[
      { id: 'keep', label: 'Keep it' },
      { id: 'delete', label: row.preset.builtin ? 'Restore built-in' : 'Delete', kind: 'danger' },
    ]}
  />
{/if}

<style>
  .presets {
    max-width: var(--page-wide);
    margin: 0 auto;
    padding: 1.5rem 2rem 3rem;
    display: grid;
    gap: 1.25rem;
  }
  header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 1rem;
  }
  h1 {
    margin: 0 0 0.25rem;
  }
  h2,
  h3,
  h4 {
    margin: 0;
  }
  .layout {
    display: grid;
    grid-template-columns: 17rem minmax(0, 1fr);
    gap: 1.25rem;
    align-items: start;
  }
  ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 0.3rem;
  }
  .item {
    width: 100%;
    display: grid;
    grid-template-columns: 3.5rem 1fr auto;
    align-items: center;
    gap: 0.5rem;
    text-align: left;
    padding: 0.5rem 0.65rem;
    border: 1px solid var(--line);
    border-radius: var(--radius-sm);
    background: var(--surface);
    cursor: pointer;
  }
  .item:hover {
    border-color: var(--input-border);
  }
  .item[aria-current='true'] {
    border-color: var(--accent);
    background: var(--accent-soft);
  }
  .kind {
    color: var(--ink-2);
    font-size: 0.8rem;
  }
  .name {
    font-weight: 600;
  }
  .editor {
    display: grid;
    gap: 1rem;
    min-width: 0;
  }
  .bar {
    display: flex;
    align-items: center;
    gap: 0.6rem;
  }
  .grow {
    flex: 1;
  }
  form {
    display: grid;
    gap: 1rem;
  }
  fieldset {
    border: 1px solid var(--line);
    border-radius: var(--radius);
    background: var(--surface);
    padding: 0.8rem 1.1rem 1.1rem;
    margin: 0;
    min-inline-size: 0;
    display: grid;
    gap: 0.9rem;
  }
  fieldset fieldset {
    border-style: dashed;
  }
  legend {
    padding: 0 0.4rem;
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(17rem, 1fr));
    gap: 0.9rem 1.1rem;
  }
  .size {
    display: grid;
    grid-template-columns: minmax(6rem, 1fr) 6rem auto 6rem auto;
    gap: 0.5rem;
    align-items: center;
  }
  .checks {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem 1.25rem;
  }
  .check {
    display: inline-flex;
    gap: 0.4rem;
    align-items: center;
  }
  .actions {
    display: flex;
    gap: 0.75rem;
    align-items: center;
  }
  .plain-sizes {
    margin: 0;
    padding-left: 1.1rem;
    list-style: disc;
  }
  .sample {
    display: grid;
    gap: 0.5rem;
  }
  .sample img {
    max-width: 16rem;
    border-radius: var(--radius-sm);
    border: 1px solid var(--line);
  }
  .swatches {
    display: flex;
    height: 1.5rem;
    max-width: 16rem;
    border-radius: var(--radius-sm);
    overflow: hidden;
  }
  .swatches span {
    flex: 1;
  }
</style>
