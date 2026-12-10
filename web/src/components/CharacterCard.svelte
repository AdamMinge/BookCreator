<script lang="ts">
  import { api, ApiError } from '../lib/api'
  import { canChooseFolder, chooseFolder } from '../lib/desktop'
  import { message as errorMessage } from '../lib/errors'
  import { CardSaves } from '../lib/cardSaves.svelte'
  import { inUseNote } from '../lib/subjects'
  import type { AnimalBody, BookPayload, Character, CharacterKind, ItemStatus, JobRun } from '../lib/types'
  import DesignPanel from './DesignPanel.svelte'
  import Select from './Select.svelte'
  import { STORY_MODEL_MISSING } from './StoryModelMissing.svelte'
  import SubjectCard from './SubjectCard.svelte'
  import ViewsPanel from './ViewsPanel.svelte'

  let {
    book,
    character,
    runs,
    onbook,
    lead = false,
    noModel = false,
  }: {
    book: BookPayload
    character: Character
    runs: JobRun[]
    onbook: (payload: BookPayload) => void
    /** This card has the screen's one primary action (the first character that needs the author). */
    lead?: boolean
    /** The story model is not installed: "Write from description" cannot be used (the step's note says why). */
    noModel?: boolean
  } = $props()

  const bookId = $derived(book.spec.id)
  const status = $derived<ItemStatus | undefined>(book.statuses.references[character.id])
  const reason = $derived(book.statuses.reference_reasons?.[character.id] ?? null)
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
  let looks = $state(character.looks)
  const LOOKS_MAX = 400 // the API refuses more
  // svelte-ignore state_referenced_locally
  let animalBody = $state<AnimalBody>(character.animal_body)
  // svelte-ignore state_referenced_locally
  let outfits = $state(Object.entries(character.outfits).map(([key, text]) => ({ key, text })))
  // svelte-ignore state_referenced_locally
  let defaultOutfit = $state(character.default_outfit)
  let newOutfit = $state('')
  let nameError = $state<string | null>(null)
  let outfitError = $state<string | null>(null)

  let message = $state<string | null>(null)

  const base = $derived(`/books/${encodeURIComponent(bookId)}`)
  const mine = $derived(`${base}/characters/${encodeURIComponent(character.id)}`)

  // The card's saves go one after another; `flush` waits for them and sends failed edits again.
  const saves = new CardSaves(() => mine, (payload) => onbook(payload))
  const { flush, send, save, refused } = saves

  function saveName(): void {
    if (!name.trim()) {
      nameError = 'A character needs a name.'
      refused(['name'])
      return
    }
    nameError = null
    void save({ name: name.trim() })
  }

  // "Write from description": the story model drafts the line; it fills the box and is saved
  // like typing (the route itself saves nothing). The description it reads is saved first.
  let writing = $state(false)
  let writeError = $state<string | null>(null)
  async function writeLooks(): Promise<void> {
    writing = true
    writeError = null
    try {
      await flush()
      const answer = await api.post<{ looks: string }>(`${mine}/looks`)
      looks = answer.looks
      void save({ looks }).catch(() => {}) // a failure shows in the card's save state
    } catch (e) {
      writeError = errorMessage(e, 'Could not write the line.')
    } finally {
      writing = false
    }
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

  // A character the story or a picture uses is not removed at once: say where it is, and offer to
  // take it out everywhere.
  let problem = $state<string | null>(null)
  let offerEverywhere = $state(false)
  async function remove(everywhere = false): Promise<void> {
    problem = null
    offerEverywhere = false
    if (await send(() => api.del<BookPayload>(everywhere ? `${mine}?everywhere=true` : mine))) return
    const why = saves.lastFailure
    if (!(why instanceof ApiError)) return
    if (why.code === 'in_use') {
      const note = inUseNote(character.name, why.usages ?? [])
      problem = note?.text ?? why.message
      offerEverywhere = note !== null && !note.speaks
    } else if (everywhere) problem = why.message
  }

  const uid = $derived(`char-${character.id}`)
</script>

<SubjectCard
  {bookId}
  name={character.name}
  focusKey="character/{character.id}"
  kindLabel="Character"
  {status}
  {reason}
  {readOnly}
  saveState={saves.state}
  saveError={saves.error}
  {look}
  {usedIn}
  photos={character.photos}
  onaddphotos={addPhotos}
  onremovephoto={removePhoto}
  canExport={status === 'fresh' || status === 'accepted' || status === 'stale'}
  onexport={exportPackage}
  onremove={() => remove()}
  note={message}
  {problem}
  problemAction={offerEverywhere ? { label: `Take ${character.name} out everywhere`, onclick: () => remove(true) } : null}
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
        <Select
          id="{uid}-kind"
          value={kind}
          disabled={readOnly}
          options={[
            { value: 'human', label: 'Human' },
            { value: 'animal', label: 'Animal' },
            { value: 'other', label: 'Something else' },
          ]}
          onchange={(next) => {
            kind = next as CharacterKind
            save({ kind })
          }}
        />
      </div>
      {#if kind === 'animal'}
        <div class="field">
          <label for="{uid}-body">Body</label>
          <Select
            id="{uid}-body"
            value={animalBody}
            disabled={readOnly}
            options={[
              { value: 'real', label: 'Real animal' },
              { value: 'storybook', label: 'Storybook animal (stands, wears clothes)' },
            ]}
            onchange={(next) => {
              animalBody = next as AnimalBody
              save({ animal_body: animalBody })
            }}
          />
        </div>
      {/if}
      <div class="field">
        <label for="{uid}-role">Role in the story</label>
        <input id="{uid}-role" class="input" bind:value={role} disabled={readOnly} placeholder="The brave little sister" onchange={() => save({ role })} />
      </div>
      <div class="field wide">
        <label for="{uid}-description">What they look like</label>
        <textarea id="{uid}-description" class="textarea" rows="3" bind:value={description} disabled={readOnly} placeholder="Age, hair, face, build, anything that must stay the same in every picture" onchange={() => save({ description })}></textarea>
      </div>
      <div class="field wide">
        <label for="{uid}-looks">Drawn as</label>
        <textarea id="{uid}-looks" class="textarea" rows="2" bind:value={looks} maxlength={LOOKS_MAX} disabled={readOnly} aria-describedby="{uid}-looks-hint" onchange={() => save({ looks })}></textarea>
        <p id="{uid}-looks-hint" class="muted hint">In English. The pictures use this. Leave empty to use the description. At most {LOOKS_MAX} characters.</p>
        <div class="write">
          <button
            type="button"
            class="btn small"
            disabled={readOnly || writing || noModel}
            aria-describedby={noModel ? STORY_MODEL_MISSING : undefined}
            onclick={writeLooks}>Write from description</button
          >
        </div>
        {#if writeError}<p class="error" role="alert">{writeError}</p>{/if}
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
    color: var(--tone-bad-fg);
    font-size: 0.9rem;
  }
  .outfits {
    border: 1px solid var(--border);
    border-radius: var(--radius-s);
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
  .write {
    display: flex;
  }
  .hint {
    margin: 0;
    font-size: 0.85rem;
  }
</style>
