<script lang="ts">
  import { api, ApiError } from '../lib/api'
  import { CardSaves } from '../lib/cardSaves.svelte'
  import { canRemoveFromStory, inUseNote } from '../lib/subjects'
  import type { BookPayload, ItemStatus, JobRun, Place, PlaceKind } from '../lib/types'
  import DesignPanel from './DesignPanel.svelte'
  import ScenePicker from './ScenePicker.svelte'
  import Select from './Select.svelte'
  import SubjectCard from './SubjectCard.svelte'

  // The card of a place or a thing: what it is called, what it looks like, its photos, its look
  // (made, chosen and approved like a character's design, with no views) and the pictures it is in.
  let {
    book,
    place,
    runs,
    onbook,
    lead = false,
  }: {
    book: BookPayload
    place: Place
    runs: JobRun[]
    onbook: (payload: BookPayload) => void
    /** This card has the screen's one primary action (the first that needs the author). */
    lead?: boolean
  } = $props()

  const NAME_MAX = 80
  const DESCRIPTION_MAX = 600

  const bookId = $derived(book.spec.id)
  const status = $derived<ItemStatus | undefined>(book.statuses.references[place.id])
  const reason = $derived(book.statuses.reference_reasons?.[place.id] ?? null)
  const imageProvider = $derived(book.spec.generation.image_provider)
  const readOnly = $derived(book.read_only)
  const usedIn = $derived(book.statuses.used_in?.[place.id] ?? [])
  // the look is one picture; the pictures change when the plan or the pictures using it change
  const look = $derived(
    Object.entries(book.state.references?.[place.id]?.files ?? {}).map(([role, path]) => ({
      path,
      label: role === 'canonical' ? 'design' : role,
    })),
  )
  const scenesKey = $derived(`${book.state.current?.plan ?? ''}|${usedIn.join(',')}`)

  // The card owns what is being typed; what the server last confirmed is `place`.
  // svelte-ignore state_referenced_locally
  let name = $state(place.name)
  // svelte-ignore state_referenced_locally
  let kind = $state<PlaceKind>(place.kind)
  // svelte-ignore state_referenced_locally
  let description = $state(place.description)
  let nameError = $state<string | null>(null)
  let problem = $state<string | null>(null)

  const base = $derived(`/books/${encodeURIComponent(bookId)}`)
  const mine = $derived(`${base}/places/${encodeURIComponent(place.id)}`)

  // The card's saves go one after another; `flush` waits for them and sends failed edits again.
  const saves = new CardSaves(() => mine, (payload) => onbook(payload))
  const { flush, send, save, refused } = saves

  function saveName(): void {
    if (!name.trim()) {
      nameError = 'A place or thing needs a name.'
      refused(['name'])
      return
    }
    nameError = null
    void save({ name: name.trim() })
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

  // When only the story's beats name it, the author may take it out of the story too.
  let offerStory = $state(false)

  async function remove(fromStory = false): Promise<void> {
    problem = null
    offerStory = false
    if (await send(() => api.del<BookPayload>(fromStory ? `${mine}?from_story=true` : mine))) return
    const why = saves.lastFailure
    // A place a picture or a story beat uses is not removed: say where it is used and what to do.
    if (why instanceof ApiError && why.code === 'in_use') {
      const where = why.usages ?? []
      problem = inUseNote(place.name, 'place', where) ?? why.message
      offerStory = canRemoveFromStory('place', where)
    } else if (fromStory && why instanceof ApiError) {
      problem = why.message
      offerStory = true // nothing was changed: the author may try again
    }
  }

  const uid = $derived(`place-${place.id}`)
  const what = $derived(place.kind === 'thing' ? 'thing' : 'place')
</script>

<SubjectCard
  {bookId}
  name={place.name}
  focusKey="place/{place.id}"
  kindLabel={place.kind === 'thing' ? 'Thing' : 'Place'}
  {status}
  {reason}
  {readOnly}
  saveState={saves.state}
  saveError={saves.error}
  {look}
  {usedIn}
  photos={place.photos}
  useWithOpenai={place.use_photos_with_openai}
  {imageProvider}
  photoOf={what}
  onaddphotos={addPhotos}
  onremovephoto={removePhoto}
  ontogglephotos={(value) => save({ use_photos_with_openai: value })}
  onremove={() => remove()}
  {problem}
  problemAction={offerStory ? { label: 'Remove it from the story too', onclick: () => remove(true) } : null}
>
  {#snippet fields()}
    <div class="fields">
      <div class="field">
        <label for="{uid}-name">Name</label>
        <input
          id="{uid}-name"
          class="input"
          bind:value={name}
          maxlength={NAME_MAX}
          disabled={readOnly}
          aria-invalid={nameError !== null}
          onchange={saveName}
        />
        {#if nameError}<p class="error" role="alert">{nameError}</p>{/if}
      </div>
      <div class="field">
        <label for="{uid}-kind">Kind</label>
        <Select
          id="{uid}-kind"
          value={kind}
          disabled={readOnly}
          options={[
            { value: 'place', label: 'Place' },
            { value: 'thing', label: 'Thing' },
          ]}
          onchange={(next) => {
            kind = next as PlaceKind
            save({ kind })
          }}
        />
      </div>
      <div class="field wide">
        <label for="{uid}-description">What it looks like</label>
        <textarea
          id="{uid}-description"
          class="textarea"
          rows="3"
          bind:value={description}
          maxlength={DESCRIPTION_MAX}
          disabled={readOnly}
          placeholder={kind === 'thing'
            ? 'Shape, size, colours, markings: anything that must stay the same in every picture'
            : 'Layout, landmarks, colours: anything that must stay the same in every picture'}
          aria-describedby="{uid}-description-hint"
          onchange={() => save({ description })}
        ></textarea>
        <p id="{uid}-description-hint" class="muted hint">Keep it short: at most {DESCRIPTION_MAX} characters. It goes into every picture request.</p>
      </div>
    </div>
  {/snippet}

  {#snippet extra()}
    <DesignPanel {book} subjectId={place.id} {flush} {usedIn} {runs} {onbook} {lead} />
    <ScenePicker {bookId} subjectId={place.id} name={place.name} {readOnly} refresh={scenesKey} {onbook} />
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
  .hint {
    margin: 0;
    font-size: 0.85rem;
  }
</style>
