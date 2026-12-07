<script lang="ts">
  import { api } from '../lib/api'
  import { canChooseFolder, chooseFolder } from '../lib/desktop'
  import { message as errorMessage } from '../lib/errors'
  import type { SaveState as SaveStateName } from '../lib/autosave'
  import type { BookPayload, Character, CharacterKind, ItemStatus, JobRun } from '../lib/types'
  import DesignPanel from './DesignPanel.svelte'
  import SubjectCard from './SubjectCard.svelte'
  import ViewsPanel from './ViewsPanel.svelte'

  let {
    book,
    character,
    runs,
    onbook,
    lead = false,
  }: {
    book: BookPayload
    character: Character
    runs: JobRun[]
    onbook: (payload: BookPayload) => void
    /** This card has the screen's one primary action (the first character that needs the author). */
    lead?: boolean
  } = $props()

  const bookId = $derived(book.spec.id)
  const status = $derived<ItemStatus | undefined>(book.statuses.references[character.id])
  const reason = $derived(book.statuses.reference_reasons?.[character.id] ?? null)
  const imageProvider = $derived(book.spec.generation.image_provider)
  const readOnly = $derived(book.read_only)
  const usedIn = $derived(book.statuses.used_in?.[character.id] ?? [])
  const ROLE_WORDS: Record<string, string> = { canonical: 'design', face: 'face', body: 'full body', three_quarter: 'three-quarter' }
  const look = $derived(
    Object.entries(book.state.references?.[character.id]?.files ?? {})
      .sort(([a], [b]) => Object.keys(ROLE_WORDS).indexOf(a) - Object.keys(ROLE_WORDS).indexOf(b))
      .map(([role, path]) => ({ path, label: ROLE_WORDS[role] ?? role })),
  )
  let viewsReady = $state(false)
  let viewsWhy = $state<string | null>(null)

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

  /** An edit the card refuses itself is not saved; an earlier failed edit of the same fields is
  then forgotten too, so that `flush` never sends a value the author has since changed. */
  function refused(keys: string[]): void {
    failed = Object.fromEntries(Object.entries(failed).filter(([key]) => !keys.includes(key)))
  }

  function saveName(): void {
    if (!name.trim()) {
      nameError = 'A character needs a name.'
      refused(['name'])
      return
    }
    nameError = null
    void save({ name: name.trim() })
  }

  function saveOutfits(): void {
    if (!outfits.some((o) => o.key === defaultOutfit)) {
      outfitError = 'Choose which outfit is the default.'
      refused(['outfits', 'default_outfit'])
      return
    }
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

  const remove = () => send(() => api.del<BookPayload>(mine))

  const uid = $derived(`char-${character.id}`)
</script>

<SubjectCard
  {bookId}
  name={character.name}
  kindLabel="Character"
  {status}
  {reason}
  {readOnly}
  saveState={shownState}
  saveError={shownError}
  {look}
  {usedIn}
  photos={character.photos}
  useWithOpenai={character.use_photos_with_openai}
  {imageProvider}
  onaddphotos={addPhotos}
  onremovephoto={removePhoto}
  ontogglephotos={(value) => save({ use_photos_with_openai: value })}
  canExport={status === 'fresh' || status === 'accepted' || status === 'stale'}
  onexport={exportPackage}
  onremove={remove}
  note={message}
>
  {#snippet fields()}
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
  {/snippet}

  {#snippet extra()}
    <DesignPanel {book} subjectId={character.id} {flush} {usedIn} {runs} {onbook} {lead} ready={viewsReady} notReady={viewsWhy}>
      {#snippet views({ design, disabled, making })}
        <ViewsPanel
          {book}
          characterId={character.id}
          {design}
          {disabled}
          {making}
          {lead}
          {runs}
          {onbook}
          {flush}
          bind:ready={viewsReady}
          bind:why={viewsWhy}
        />
      {/snippet}
    </DesignPanel>
  {/snippet}
</SubjectCard>

<style>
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
</style>
