<script lang="ts">
  import { api } from '../lib/api'
  import { canChooseFolder, chooseFolder } from '../lib/desktop'
  import { message as errorMessage } from '../lib/errors'
  import type { SaveState as SaveStateName } from '../lib/autosave'
  import type { BookPayload, Character, CharacterKind, ItemStatus, JobRun } from '../lib/types'
  import ConfirmDialog from './ConfirmDialog.svelte'
  import LookPanel from './LookPanel.svelte'
  import PhotoInput from './PhotoInput.svelte'
  import SaveState from './SaveState.svelte'

  let {
    bookId,
    character,
    status,
    reason = null,
    imageProvider,
    readOnly,
    runs,
    onbook,
  }: {
    bookId: string
    character: Character
    status: ItemStatus | undefined
    reason?: string | null
    imageProvider: 'openai' | 'local'
    readOnly: boolean
    runs: JobRun[]
    onbook: (payload: BookPayload) => void
  } = $props()

  // The card owns what is being typed; what the server last confirmed is `character`.
  // svelte-ignore state_referenced_locally
  let name = $state(character.name)
  // svelte-ignore state_referenced_locally
  let kind = $state<CharacterKind>(character.kind)
  // svelte-ignore state_referenced_locally
  let role = $state(character.role)
  // svelte-ignore state_referenced_locally
  let description = $state(character.description)
  // svelte-ignore state_referenced_locally
  let personality = $state(character.personality)
  // svelte-ignore state_referenced_locally
  let outfits = $state(Object.entries(character.outfits).map(([key, text]) => ({ key, text })))
  // svelte-ignore state_referenced_locally
  let defaultOutfit = $state(character.default_outfit)
  let newOutfit = $state('')
  let nameError = $state<string | null>(null)
  let outfitError = $state<string | null>(null)

  let saveState = $state<SaveStateName>('saved')
  let saveError = $state<string | null>(null)
  let message = $state<string | null>(null)
  let confirmRemove = $state(false)

  const base = $derived(`/books/${encodeURIComponent(bookId)}`)
  const mine = $derived(`${base}/characters/${encodeURIComponent(character.id)}`)

  // Every save of the card goes through one chain, one after another: a save never overtakes an
  // earlier one, and `flush` can wait for all of them.
  let chain: Promise<unknown> = Promise.resolve()

  function queue<T>(work: () => Promise<T>): Promise<T | undefined> {
    const next = chain.then(async () => {
      saveState = 'saving'
      saveError = null
      try {
        const result = await work()
        saveState = 'saved'
        return result
      } catch (e) {
        saveState = 'error'
        saveError = errorMessage(e)
        return undefined
      }
    })
    chain = next
    return next
  }

  // Field edits whose save failed, with the value the author typed. A later save of another field
  // does not make them saved: they stay here, and the card reads "Could not save", until that field
  // saves. `flush` sends them again before anything is made from the card.
  let failed = $state<Record<string, unknown>>({})
  let failedWhy = $state<string | null>(null)
  const unsavedFields = $derived(Object.keys(failed).length > 0)
  const shownState = $derived<SaveStateName>(saveState === 'saving' || !unsavedFields ? saveState : 'error')
  const shownError = $derived(saveState === 'error' ? saveError : unsavedFields ? failedWhy : null)

  async function settled(): Promise<void> {
    let tail: Promise<unknown>
    do {
      tail = chain
      await tail
    } while (tail !== chain) // a save queued meanwhile is waited for too
  }

  /** Wait until every save of the card has landed, sending failed field edits again. Throws, with
  the reason, if one still fails: nothing is made or approved from an edit the server does not have. */
  async function flush(): Promise<void> {
    await settled()
    if (unsavedFields) {
      await save({ ...failed })
      await settled()
    }
    if (unsavedFields) throw new Error(`Your last edit could not be saved: ${failedWhy ?? 'unknown problem'}`)
  }

  /** Send `request`; its answer is the book as the server now has it. */
  const send = (request: () => Promise<BookPayload>) =>
    queue(async () => {
      const payload = await request()
      onbook(payload)
      return payload
    })

  /** Save some fields of the card. A field that fails is remembered until it saves. */
  const save = (fields: Record<string, unknown>) =>
    queue(async () => {
      try {
        const payload = await api.put<BookPayload>(mine, fields)
        onbook(payload)
        failed = Object.fromEntries(Object.entries(failed).filter(([key]) => !(key in fields)))
        return payload
      } catch (e) {
        failed = { ...failed, ...fields }
        failedWhy = errorMessage(e)
        throw e
      }
    })

  function saveName(): void {
    if (!name.trim()) {
      nameError = 'A character needs a name.'
      return
    }
    nameError = null
    void save({ name: name.trim() })
  }

  function saveOutfits(): void {
    outfitError = null
    void save({
      outfits: Object.fromEntries(outfits.map((o) => [o.key, o.text])),
      default_outfit: defaultOutfit,
    })
  }

  function addOutfit(): void {
    const key = newOutfit.trim()
    if (!key) return
    if (outfits.some((o) => o.key === key)) {
      outfitError = `There is already an outfit called ${key}.`
      return
    }
    outfits.push({ key, text: '' })
    newOutfit = ''
    saveOutfits()
  }

  function removeOutfit(key: string): void {
    outfits = outfits.filter((o) => o.key !== key)
    saveOutfits()
  }

  async function addPhotos(files: File[]): Promise<void> {
    for (const file of files) {
      const form = new FormData()
      form.append('file', file)
      if (!(await send(() => api.upload<BookPayload>(`${mine}/photos`, form)))) return
    }
  }

  /** Only the named photo goes: a photo added a moment ago (in another window too) stays. */
  const removePhoto = (path: string) =>
    send(() => api.del<BookPayload>(`${mine}/photos/${encodeURIComponent(path.split('/').pop() ?? path)}`))

  async function exportPackage(): Promise<void> {
    message = null
    try {
      if (canChooseFolder()) {
        const folder = await chooseFolder()
        if (!folder) return
        const saved = await api.post<{ path: string }>(`${mine}/export`, { folder })
        message = `Saved to ${saved.path}`
      } else {
        const link = document.createElement('a')
        link.href = `/api${mine}/export`
        link.download = `${character.id}.bookcreator-character.zip`
        link.click()
        message = 'The package is downloading.'
      }
    } catch (e) {
      message = errorMessage(e, 'Could not export the character.')
    }
  }

  async function remove(choice: string): Promise<void> {
    confirmRemove = false
    if (choice !== 'remove') return
    await send(() => api.del<BookPayload>(mine))
  }

  const badge = $derived(
    status === 'fresh' || status === 'accepted'
      ? { text: 'Approved', kind: 'done' }
      : status === 'stale'
        ? { text: 'Out of date', kind: 'stale' }
        : { text: 'Not approved', kind: '' },
  )
  const uid = $derived(`char-${character.id}`)
</script>

<article class="card character" aria-label={character.name}>
  <header>
    <h3>{character.name}</h3>
    <span class="badge {badge.kind}">{badge.text}</span>
    <span class="grow"></span>
    <SaveState state={shownState} message={shownError} />
  </header>
  {#if status === 'stale' && reason}
    <p class="banner warning reason" role="status">{reason} Make the pictures again and approve them, or keep the old look.</p>
  {/if}

  <div class="fields">
    <div class="field">
      <label for="{uid}-name">Name</label>
      <input id="{uid}-name" class="input" bind:value={name} disabled={readOnly} aria-invalid={nameError !== null} onchange={saveName} />
      {#if nameError}<p class="error" role="alert">{nameError}</p>{/if}
    </div>
    <div class="field">
      <label for="{uid}-kind">Kind</label>
      <select id="{uid}-kind" class="select" bind:value={kind} disabled={readOnly} onchange={() => save({ kind })}>
        <option value="human">Human</option>
        <option value="animal">Animal</option>
        <option value="other">Something else</option>
      </select>
    </div>
    <div class="field">
      <label for="{uid}-role">Role in the story</label>
      <input id="{uid}-role" class="input" bind:value={role} disabled={readOnly} placeholder="The brave little sister" onchange={() => save({ role })} />
    </div>
    <div class="field wide">
      <label for="{uid}-description">What they look like</label>
      <textarea id="{uid}-description" class="textarea" rows="3" bind:value={description} disabled={readOnly} placeholder="Age, hair, face, build, anything that must stay the same in every picture" onchange={() => save({ description })}></textarea>
    </div>
    <div class="field wide">
      <label for="{uid}-personality">Personality</label>
      <textarea id="{uid}-personality" class="textarea" rows="2" bind:value={personality} disabled={readOnly} onchange={() => save({ personality })}></textarea>
    </div>
  </div>

  <fieldset class="outfits">
    <legend>Outfits</legend>
    {#each outfits as outfit (outfit.key)}
      <div class="outfit">
        <input type="radio" name="{uid}-default" value={outfit.key} bind:group={defaultOutfit} disabled={readOnly} aria-label="{outfit.key} is the default outfit" onchange={saveOutfits} />
        <span class="key">{outfit.key}</span>
        <input class="input" bind:value={outfit.text} disabled={readOnly} aria-label="What {outfit.key} looks like" placeholder="What they wear" onchange={saveOutfits} />
        <button type="button" class="btn small quiet" disabled={readOnly || outfit.key === defaultOutfit} aria-label="Remove outfit {outfit.key}" onclick={() => removeOutfit(outfit.key)}>Remove</button>
      </div>
    {/each}
    <div class="outfit add">
      <input class="input" bind:value={newOutfit} disabled={readOnly} aria-label="Name of a new outfit" placeholder="New outfit, e.g. pyjamas" onkeydown={(e) => e.key === 'Enter' && addOutfit()} />
      <button type="button" class="btn small" disabled={readOnly || !newOutfit.trim()} onclick={addOutfit}>Add outfit</button>
    </div>
    {#if outfitError}<p class="error" role="alert">{outfitError}</p>{/if}
    <p class="muted hint">The selected outfit is the default: the one the reference pictures show.</p>
  </fieldset>

  <div class="photos">
    <h4>Photos</h4>
    <PhotoInput
      {bookId}
      photos={character.photos}
      useWithOpenai={character.use_photos_with_openai}
      {imageProvider}
      disabled={readOnly}
      onadd={addPhotos}
      onremove={removePhoto}
      ontoggle={(value) => save({ use_photos_with_openai: value })}
    />
  </div>

  <LookPanel {bookId} {character} {status} {readOnly} {runs} {onbook} {flush} />

  <footer>
    <button type="button" class="btn small" disabled={status !== 'fresh' && status !== 'accepted' && status !== 'stale'} onclick={exportPackage}>Export…</button>
    <button type="button" class="btn small danger" disabled={readOnly} onclick={() => (confirmRemove = true)}>Remove…</button>
    {#if message}<span class="muted" role="status">{message}</span>{/if}
  </footer>
</article>

{#if confirmRemove}
  <ConfirmDialog
    title="Remove {character.name}?"
    message="They leave this book. Their pictures stay in the book's folder."
    dismissId="keep"
    onchoose={remove}
    choices={[
      { id: 'keep', label: 'Keep them' },
      { id: 'remove', label: 'Remove', kind: 'danger' },
    ]}
  />
{/if}

<style>
  .character {
    padding: 1.1rem 1.25rem 1.25rem;
    display: grid;
    gap: 1rem;
  }
  header {
    display: flex;
    align-items: center;
    gap: 0.75rem;
  }
  h3,
  h4 {
    margin: 0;
  }
  .grow {
    flex: 1;
  }
  .reason {
    margin: 0;
  }
  .fields {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr));
    gap: 0.75rem 1rem;
  }
  .field {
    display: grid;
    gap: 0.25rem;
    align-content: start;
  }
  .field.wide {
    grid-column: 1 / -1;
  }
  label {
    font-weight: 600;
    font-size: 0.9rem;
  }
  .error {
    margin: 0;
    color: var(--danger);
    font-size: 0.9rem;
  }
  .outfits {
    border: 1px solid var(--line);
    border-radius: var(--radius-sm);
    display: grid;
    gap: 0.5rem;
    padding: 0.75rem 1rem;
  }
  legend {
    font-weight: 600;
    padding: 0 0.3rem;
  }
  .outfit {
    display: grid;
    grid-template-columns: auto 7rem minmax(0, 1fr) auto;
    gap: 0.5rem;
    align-items: center;
  }
  .outfit.add {
    grid-template-columns: minmax(0, 1fr) auto;
  }
  .key {
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .hint {
    margin: 0;
    font-size: 0.85rem;
  }
  .photos {
    display: grid;
    gap: 0.5rem;
  }
  footer {
    display: flex;
    gap: 0.6rem;
    align-items: center;
    flex-wrap: wrap;
  }
</style>
