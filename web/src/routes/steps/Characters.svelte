<script lang="ts">
  import CharacterCard from '../../components/CharacterCard.svelte'
  import StepFooter from '../../components/StepFooter.svelte'
  import StepHeader from '../../components/StepHeader.svelte'
  import StoryModelMissing from '../../components/StoryModelMissing.svelte'
  import { tick } from 'svelte'
  import { createAction } from '../../lib/action.svelte'
  import { api } from '../../lib/api'
  import { focusTarget } from '../../lib/focus'
  import { continueTo } from '../../lib/steps'
  import { isApproved, makeMissingLooks } from '../../lib/subjects'
  import type { BookPayload, JobRun } from '../../lib/types'

  let {
    bookId,
    book,
    runs,
    onbook,
    focus = null,
  }: {
    bookId: string
    book: BookPayload
    runs: JobRun[]
    onbook: (payload: BookPayload) => void
    /** A link asked for a card ("place/garden", "character/max"): it takes the focus. */
    focus?: string | null
  } = $props()

  let focused: string | null = null
  $effect(() => {
    if (!focus) focused = null // the address let go of it: a link may ask for it again
    if (!focus || focus === focused) return
    focused = focus
    void tick().then(() => focusTarget(focus))
  })

  let newName = $state('')
  let message = $state<string | null>(null)
  const act = createAction()
  let fileInput: HTMLInputElement

  const readOnly = $derived(book.read_only)
  const base = $derived(`/books/${encodeURIComponent(bookId)}`)

  // Without the engine or a story model "Write from description" cannot be used: the note says why.
  let storyModelMissing = $state(false)
  $effect(() => {
    if (readOnly) return
    const asked = base
    api
      .get<{ story_model_missing?: boolean }>(`${asked}/story-model`)
      .then((answer) => {
        if (asked === base) storyModelMissing = answer?.story_model_missing === true
      })
      .catch(() => {}) // the button then fails with the reason, as before
  })
  const noModel = $derived(storyModelMissing && !readOnly && book.spec.characters.length > 0)

  function attempt<T>(work: () => Promise<T>): Promise<T | undefined> {
    message = null
    return act.run(work)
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

  // One primary on the screen: the next step of the first character that needs the author; once
  // every one is approved, going on to the places and things. Going on is always possible: only the
  // pictures need the looks.
  const characters = $derived(book.spec.characters)
  const approvedCount = $derived(characters.filter((c) => isApproved(book.statuses.references[c.id])).length)
  const lead = $derived(characters.find((c) => !isApproved(book.statuses.references[c.id]))?.id ?? null)
  const without = $derived(characters.filter((c) => book.statuses.references[c.id] === 'missing').length)
  const makeAll = async () => {
    const started = await attempt(() => makeMissingLooks(book, 'character', runs))
    if (started !== undefined)
      message = started > 0 ? `Making designs for ${started} ${started === 1 ? 'character' : 'characters'}. Choose from them as they are done.` : 'Every character has designs already, or they are being made.'
  }
  const stale = $derived(characters.filter((c) => book.statuses.references[c.id] === 'stale').length)
  const footerStatus = $derived(
    characters.length === 0
      ? 'No characters yet.'
      : `${approvedCount} of ${characters.length} ${characters.length === 1 ? 'character' : 'characters'} approved` +
          (stale > 0 ? ` · ${stale} out of date` : ''),
  )
</script>

<section class="characters">
  <StepHeader title="Characters">
    {#snippet intro()}
      The characters that matter in the story. Read and change them first: no picture is made until you ask. Then design how each looks and approve it. Every illustration is drawn from these looks.
    {/snippet}
  </StepHeader>

  <div class="add card">
    <label for="new-character">New character</label>
    <input id="new-character" class="input" bind:value={newName} disabled={readOnly} placeholder="Name" onkeydown={(e) => e.key === 'Enter' && add()} />
    <button type="button" class="btn" disabled={readOnly || act.working || !newName.trim()} onclick={add}>Add character</button>
    <input bind:this={fileInput} type="file" accept=".zip,application/zip" class="visually-hidden" id="import-character" disabled={readOnly} onchange={importPackage} />
    <label class="btn" class:disabled={readOnly} for="import-character">Import…</label>
  </div>

  {#if noModel}<StoryModelMissing actions="Write from description" writer={book.spec.generation.story_writer} />{/if}
  {#if act.error}<div class="banner error" role="alert">{act.error}</div>{/if}
  {#if message}<div class="banner" role="status">{message}</div>{/if}

  {#each characters as character (character.id)}
    <CharacterCard {book} {character} {runs} {onbook} lead={character.id === lead} {noModel} />
  {:else}
    <p class="muted empty">No characters yet. They are listed here once the story is written. You can also add one above, or import one from another book.</p>
  {/each}

  <StepFooter
    status={footerStatus}
    primary={lead === null ? continueTo(bookId, 'characters') : undefined}
    secondary={[
      ...(without > 1 ? [{ label: 'Make all designs', onclick: makeAll, disabled: readOnly || act.working }] : []),
      ...(lead === null ? [] : [continueTo(bookId, 'characters')]),
    ]}
  />
</section>

<style>
  .characters {
    display: grid;
    gap: 1.25rem;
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
    background: var(--disabled-bg);
    color: var(--text-muted);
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
