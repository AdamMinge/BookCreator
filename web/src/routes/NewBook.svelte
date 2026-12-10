<script lang="ts">
  import { onMount } from 'svelte'
  import FormField from '../components/FormField.svelte'
  import GenreSelect from '../components/GenreSelect.svelte'
  import LanguageSelect from '../components/LanguageSelect.svelte'
  import PageTextFields from '../components/PageTextFields.svelte'
  import PresetPicker from '../components/PresetPicker.svelte'
  import { api, ApiError } from '../lib/api'
  import { navigate } from '../lib/stores'
  import type { FormatPresetInfo, StylePresetInfo } from '../lib/types'
  import { WHOLE_NUMBER, wholeNumber, type Errors } from '../lib/validate'

  interface Prefs {
    default_format: string
    default_style: string
    default_language: string
    default_audience: string
    default_content_pages: number
    default_page_text: string
    default_pictures_every: number
  }

  let formats: FormatPresetInfo[] = $state([])
  let styles: StylePresetInfo[] = $state([])
  let loading = $state(true)
  let loadError: string | null = $state(null)

  let title = $state('')
  let audience = $state('')
  let genre = $state('')
  let language = $state('')
  let pages = $state('12')
  let pageText = $state('medium')
  let picturesEvery = $state('1')
  let formatId = $state('')
  let styleId = $state('')
  let errors: Errors = $state({})
  let failure: string | null = $state(null)
  let busy = $state(false)
  // a comic's pages are panels: how much text and how many pictures they have comes from its format
  const comic = $derived(formats.find((f) => f.id === formatId)?.kind === 'comic')

  onMount(async () => {
    try {
      const [presets, prefs] = await Promise.all([
        api.get<{ formats: FormatPresetInfo[]; styles: StylePresetInfo[] }>('/presets'),
        api.get<Prefs>('/settings'),
      ])
      formats = presets.formats
      styles = presets.styles
      audience = prefs.default_audience
      language = prefs.default_language
      pages = String(prefs.default_content_pages)
      pageText = prefs.default_page_text ?? pageText
      picturesEvery = String(prefs.default_pictures_every ?? picturesEvery)
      formatId = formats.some((f) => f.id === prefs.default_format) ? prefs.default_format : (formats[0]?.id ?? '')
      styleId = styles.some((s) => s.id === prefs.default_style) ? prefs.default_style : (styles[0]?.id ?? '')
    } catch (e) {
      loadError = e instanceof Error ? e.message : 'Could not load the choices.'
    }
    loading = false
  })

  const LABELS: Record<string, string> = {
    audience: 'Audience',
    language: 'Language',
    content_pages: 'Number of story pages',
    genre: 'Genre',
  }
  const SHOWN = new Set(['title', 'language', 'content_pages', 'format_id', 'style_id'])
  // anything the server rejects that no field on this form displays must still be seen
  const unplaced = $derived(Object.entries(errors).filter(([key]) => !SHOWN.has(key)))

  function clear(key: string): void {
    if (key in errors) {
      const { [key]: _, ...rest } = errors
      errors = rest
    }
  }

  async function submit(event: Event): Promise<void> {
    event.preventDefault()
    const problems: Errors = {}
    if (!title.trim()) problems.title = 'Give your book a title.'
    if (!language.trim()) problems.language = 'Choose a language.'
    const count = wholeNumber(pages)
    if (count === null) problems.content_pages = WHOLE_NUMBER
    if (!formatId) problems.format_id = 'Choose a format.'
    if (!styleId) problems.style_id = 'Choose an art style.'
    errors = problems
    failure = null
    if (Object.keys(problems).length > 0) return

    busy = true
    try {
      const created = await api.post<{ book_id: string }>('/books', {
        title: title.trim(),
        format_id: formatId,
        style_id: styleId,
        language: language.trim(),
        audience: audience.trim(),
        content_pages: count,
        genre: genre.trim(),
        ...(comic ? {} : { page_text: pageText, pictures_every: Number(picturesEvery) }),
      })
      navigate({ name: 'book', id: created.book_id, step: null })
    } catch (e) {
      if (e instanceof ApiError && e.status === 422 && e.fields) errors = e.fields
      else failure = e instanceof Error ? e.message : 'Could not create the book.'
    } finally {
      busy = false
    }
  }
</script>

<section class="new step-column">
  <header>
    <h1>New book</h1>
    <p class="muted">Choose how it looks. You can change any of this later.</p>
  </header>

  {#if loadError}
    <div class="banner error" role="alert">{loadError}</div>
  {:else if loading}
    <p class="muted" role="status">Loading…</p>
  {:else}
    <form onsubmit={submit} novalidate>
      <div class="basics card">
        <FormField label="Title" id="nb-title" error={errors.title}>
          {#snippet children({ id, invalid, describedby })}
            <input
              {id}
              class="input"
              bind:value={title}
              oninput={() => clear('title')}
              aria-invalid={invalid}
              aria-describedby={describedby}
              autocomplete="off"
            />
          {/snippet}
        </FormField>
        <FormField label="Audience" id="nb-audience" hint="Who the book is for, in your own words.">
          {#snippet children({ id, describedby })}
            <input {id} class="input" bind:value={audience} aria-describedby={describedby} />
          {/snippet}
        </FormField>
        <FormField label="Genre" id="nb-genre" hint="Sets the tone of the story; the audience decides how dark it may get.">
          {#snippet children({ id, describedby })}
            <GenreSelect {id} bind:value={genre} {describedby} />
          {/snippet}
        </FormField>
        <FormField label="Language" id="nb-language" error={errors.language} hint="The language the story is written in.">
          {#snippet children({ id, invalid, describedby })}
            <LanguageSelect {id} bind:value={language} onchange={() => clear('language')} {invalid} {describedby} />
          {/snippet}
        </FormField>
        <FormField label="Number of story pages" id="nb-pages" error={errors.content_pages}>
          {#snippet children({ id, invalid, describedby })}
            <input {id} class="input" inputmode="numeric" bind:value={pages} oninput={() => clear('content_pages')} aria-invalid={invalid} aria-describedby={describedby} />
          {/snippet}
        </FormField>
        {#if !comic}<PageTextFields prefix="nb" bind:pageText bind:picturesEvery />{/if}
      </div>

      <PresetPicker label="Format" name="format" kind="format" items={formats} value={formatId} error={errors.format_id} onchange={(id) => ((formatId = id), clear('format_id'))} />
      <PresetPicker label="Art style" name="style" kind="style" items={styles} value={styleId} error={errors.style_id} onchange={(id) => ((styleId = id), clear('style_id'))} />

      {#each unplaced as [key, message] (key)}
        <div class="banner error" role="alert">{key ? `${LABELS[key] ?? key}: ${message}` : message}</div>
      {/each}
      {#if failure}<div class="banner error" role="alert">{failure}</div>{/if}
      <div class="actions">
        <a class="btn" href="#/">Cancel</a>
        <button type="submit" class="btn primary" disabled={busy}>Create book</button>
      </div>
    </form>
  {/if}
</section>

<style>
  .new {
    padding: 2rem 2rem 3rem;
    display: grid;
    gap: 1.5rem;
  }
  form {
    display: grid;
    gap: 1.75rem;
  }
  .basics {
    padding: 1.25rem;
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(16rem, 1fr));
    gap: 1rem 1.25rem;
  }
  .actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.6rem;
  }
</style>
