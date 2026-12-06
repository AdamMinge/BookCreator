<script lang="ts">
  import CharacterCard from '../../components/CharacterCard.svelte'
  import { api } from '../../lib/api'
  import type { BookPayload, JobRun } from '../../lib/types'

  let {
    bookId,
    book,
    runs,
    onbook,
  }: { bookId: string; book: BookPayload; runs: JobRun[]; onbook: (payload: BookPayload) => void } = $props()

  let newName = $state('')
  let error = $state<string | null>(null)
  let message = $state<string | null>(null)
  let busy = $state(false)
  let fileInput: HTMLInputElement

  const readOnly = $derived(book.read_only)
  const base = $derived(`/books/${encodeURIComponent(bookId)}`)

  async function attempt<T>(work: () => Promise<T>): Promise<T | undefined> {
    error = null
    message = null
    busy = true
    try {
      return await work()
    } catch (e) {
      error = e instanceof Error ? e.message : 'That did not work.'
      return undefined
    } finally {
      busy = false
    }
  }

  async function add(): Promise<void> {
    const name = newName.trim()
    if (!name) return
    const payload = await attempt(() => api.post<BookPayload>(`${base}/characters`, { name }))
    if (payload) {
      newName = ''
      onbook(payload)
    }
  }

  async function importPackage(): Promise<void> {
    const file = fileInput.files?.[0]
    fileInput.value = ''
    if (!file) return
    const form = new FormData()
    form.append('file', file)
    const payload = await attempt(() => api.upload<BookPayload & { character_id: string }>(`${base}/characters/import`, form))
    if (payload) {
      onbook(payload)
      message = `Imported ${payload.spec.characters.find((c) => c.id === payload.character_id)?.name ?? 'the character'}.`
    }
  }
</script>

<section class="characters">
  <header>
    <div>
      <h1>Characters</h1>
      <p class="muted">Describe each character, design how they look, then approve their reference pictures. Every illustration is drawn from them.</p>
    </div>
  </header>

  <div class="add card">
    <label for="new-character">New character</label>
    <input id="new-character" class="input" bind:value={newName} disabled={readOnly} placeholder="Name" onkeydown={(e) => e.key === 'Enter' && add()} />
    <button type="button" class="btn primary" disabled={readOnly || busy || !newName.trim()} onclick={add}>Add character</button>
    <input bind:this={fileInput} type="file" accept=".zip,application/zip" class="visually-hidden" id="import-character" disabled={readOnly} onchange={importPackage} />
    <label class="btn" class:disabled={readOnly} for="import-character">Import…</label>
  </div>

  {#if error}<div class="banner error" role="alert">{error}</div>{/if}
  {#if message}<div class="banner" role="status">{message}</div>{/if}

  {#each book.spec.characters as character (character.id)}
    <CharacterCard
      {bookId}
      {character}
      status={book.statuses.references[character.id]}
      reason={book.statuses.reference_reasons?.[character.id] ?? null}
      imageProvider={book.spec.generation.image_provider}
      {readOnly}
      {runs}
      {onbook}
    />
  {:else}
    <p class="muted empty">No characters yet. Add the first one above, or import one from another book.</p>
  {/each}
</section>

<style>
  .characters {
    display: grid;
    gap: 1.25rem;
    max-width: 62rem;
  }
  h1 {
    margin: 0 0 0.25rem;
  }
  .add {
    display: flex;
    gap: 0.75rem;
    align-items: center;
    padding: 0.8rem 1rem;
    flex-wrap: wrap;
  }
  .add .input {
    flex: 1;
    min-width: 10rem;
    width: auto;
  }
  label {
    font-weight: 600;
  }
  .add label.btn {
    font-weight: 550;
  }
  label.btn.disabled {
    opacity: 0.55;
    cursor: not-allowed;
  }
  input:focus-visible + label.btn {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  .empty {
    text-align: center;
  }
</style>
