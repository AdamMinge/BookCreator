<script lang="ts">
  import { onDestroy } from 'svelte'
  import { get } from 'svelte/store'
  import { api } from '../lib/api'
  import { createAction } from '../lib/action.svelte'
  import { createAutosave } from '../lib/autosave'
  import { message } from '../lib/errors'
  import { isLive, runKey, runsFor } from '../lib/stepRuns'
  import { hrefFor } from '../lib/stores'
  import { createViewSync } from '../lib/viewSync'
  import type {
    BookPayload,
    CandidateList,
    CastMember,
    Character,
    IllustrationInfo,
    IllustrationsView,
    JobRun,
    Place,
    Step,
  } from '../lib/types'
  import CandidateGrid from './CandidateGrid.svelte'
  import Select from './Select.svelte'

  let {
    bookId,
    info,
    characters,
    places = [],
    staleBy = null,
    readOnly,
    runs,
    onbook,
    onview,
    onchanged,
    onmore,
    onclose,
    onhandled,
  }: {
    bookId: string
    info: IllustrationInfo
    characters: Character[]
    /** The places and things the book declares: any of them can be put in the picture. */
    places?: Place[]
    /** Going back: whose new look made which pictures out of date (subject id to picture ids). */
    staleBy?: Record<string, string[]> | null
    readOnly: boolean
    runs: JobRun[]
    onbook: (payload: BookPayload) => void
    /** An edit was saved: the whole list as the server now has it. */
    onview: (view: IllustrationsView) => void
    /** Something about this picture changed (a choice, an acceptance): fetch the list again. */
    onchanged: () => void
    /** The author wants more versions: the screen says how many pictures that makes first. */
    onmore: (id: string) => void
    onclose: () => void
    /** A version of picture `id` was chosen or it was accepted as is (true), or the choice undone
     *  (false). The id is this picture's, also when the answer comes after the author moved on. */
    onhandled?: (id: string, done: boolean) => void
  } = $props()

  // This card shows one picture for its whole life (the review is keyed by the picture).
  // svelte-ignore state_referenced_locally
  const pictureId = info.id

  const target = $derived(`illustration/${info.id}`)
  const base = $derived(`/books/${encodeURIComponent(bookId)}`)
  const mine = $derived(runsFor(runs, `illustration:${info.id}`))
  const making = $derived(isLive(mine) ? (mine.find((r) => ['pending', 'running', 'paused'].includes(r.state)) ?? null) : null)

  let list = $state<CandidateList | null>(null)
  let notice = $state<string | null>(null)
  let undoable = $state(false)
  const act = createAction()

  // What is being typed. `saved*` is what the server last confirmed.
  // svelte-ignore state_referenced_locally
  let description = $state(info.description)
  // svelte-ignore state_referenced_locally
  let cast = $state<CastMember[]>(info.cast.map((m) => ({ ...m })))
  // svelte-ignore state_referenced_locally
  let placeIds = $state<string[]>([...(info.places ?? [])])
  // svelte-ignore state_referenced_locally
  let savedDescription = info.description
  // svelte-ignore state_referenced_locally
  let savedCast = JSON.stringify(info.cast)
  // svelte-ignore state_referenced_locally
  let savedPlaces = JSON.stringify(info.places ?? [])

  const descriptionMissing = $derived(description.trim() === '')

  const edits = createAutosave(async () => {
    if (description.trim() === '') return false // stays on screen until there is something to save
    const body: { description?: string; cast?: CastMember[]; places?: string[] } = {}
    if (description !== savedDescription) body.description = description
    if (JSON.stringify(cast) !== savedCast) body.cast = cast
    if (JSON.stringify(placeIds) !== savedPlaces) body.places = placeIds
    if (Object.keys(body).length === 0) return
    const next = await api.put<IllustrationsView>(`${base}/illustrations/${encodeURIComponent(info.id)}`, body)
    savedDescription = description
    savedCast = JSON.stringify(cast)
    savedPlaces = JSON.stringify(body.places ?? placeIds)
    onview(next)
    if (next.book) onbook(next.book)
  })
  const editState = edits.state
  const editError = edits.error

  // The server's version arrives (after a reload, a replan): take it unless an edit is waiting.
  $effect(() => {
    const incoming = { description: info.description, cast: JSON.stringify(info.cast), places: JSON.stringify(info.places ?? []) }
    if (get(edits.state) !== 'saved') return
    if (incoming.description !== savedDescription || incoming.cast !== savedCast || incoming.places !== savedPlaces) {
      description = incoming.description
      cast = info.cast.map((m) => ({ ...m }))
      placeIds = [...(info.places ?? [])]
      savedDescription = incoming.description
      savedCast = incoming.cast
      savedPlaces = incoming.places
    }
  })

  onDestroy(() => {
    void edits.flush()
    edits.destroy()
  })

  /** Save what is waiting. False (with the reason shown) if it could not be saved. */
  export async function flush(): Promise<boolean> {
    await edits.flush()
    const state = get(edits.state)
    if (state === 'error') {
      act.error = `Your last edit could not be saved: ${get(edits.error) ?? 'unknown problem'}`
      return false
    }
    return state === 'saved'
  }

  // The latest refresh wins: with versions arriving, an older request may answer after a newer one;
  // and a choice's answer wins over a refresh that started before it.
  const versions = createViewSync<CandidateList | null>({
    fetch: () => api.get<CandidateList>(`${base}/candidates?target=${encodeURIComponent(target)}`),
    take: (next) => (list = next),
    fail: (e) => (act.error = message(e, 'Could not load the versions.')),
  })

  // Versions appear when this picture's run (or a batch) moves on, or when what is chosen changes.
  const progress = $derived(runKey(runs))
  $effect(() => {
    progress
    info.id
    info.selected?.id
    info.candidate_count
    void versions.load()
  })

  const choose = (id: string) =>
    act.run(async () => {
      const payload = await versions.action(api.post<BookPayload>(`${base}/select`, { target, candidate_id: id }), () =>
        list ? { ...list, selected: id } : null,
      )
      onbook(payload)
      notice = `Chose version ${(list?.candidates.findIndex((c) => c.id === id) ?? 0) + 1}.`
      undoable = true
      onhandled?.(pictureId, true)
      onchanged()
    })

  /** Choose version `n` (1 is the first). False if there is no such version or it did not work. */
  export async function pick(n: number): Promise<boolean> {
    const candidate = list?.candidates[n - 1]
    if (!candidate || readOnly || act.working) return false
    if (list?.selected === candidate.id) return true
    await choose(candidate.id)
    return act.error === null
  }

  /** The version chosen now, if any. */
  export function chosen(): string | null {
    return list?.selected ?? info.selected?.id ?? null
  }

  const undo = () =>
    act.run(async () => {
      onbook(await api.post<BookPayload>(`${base}/undo-selection`, { target }))
      versions.answered() // a refresh that started before the undo is out of date
      notice = 'Choice undone.'
      undoable = false
      onhandled?.(pictureId, false)
      await versions.load()
      onchanged()
    })

  const accept = () =>
    act.run(async () => {
      if (!(await flush())) return
      onbook(await api.post<BookPayload>(`${base}/accept-stale`, { target }))
      notice = 'Kept as it is. Making new versions ends this.'
      undoable = false
      onhandled?.(pictureId, true)
      onchanged()
    })

  async function more(): Promise<void> {
    act.error = null
    if (await flush()) onmore(info.id)
  }

  function setOutfit(index: number, outfit: string): void {
    cast[index].outfit = outfit
    edits.schedule()
  }

  function removeMember(index: number): void {
    cast = cast.filter((_, i) => i !== index)
    edits.schedule()
  }

  const uid = $props.id()
  let adding = $state('')

  function addMember(characterId: string): void {
    const character = characters.find((c) => c.id === characterId)
    if (!character) return
    cast = [...cast, { character_id: character.id, outfit: character.default_outfit }]
    edits.schedule()
  }

  // Ids of places the picture still names although the book no longer declares them (an older plan
  // brought back after the place was removed): shown by id so they can be taken out.
  const removedPlaces = $derived(placeIds.filter((id) => !places.some((p) => p.id === id)))

  // The looks that made this picture out of date: each links to its card.
  const blamed = $derived(
    Object.entries(staleBy ?? {})
      .filter(([key, ids]) => key !== '_other' && ids.includes(info.id))
      .flatMap(([key]) => {
        const character = characters.find((c) => c.id === key)
        if (character) return [{ id: key, name: character.name, step: 'characters', label: 'Characters', focus: `character/${key}` }]
        const place = places.find((p) => p.id === key)
        return place ? [{ id: key, name: place.name, step: 'places', label: 'Places & things', focus: `place/${key}` }] : []
      }),
  )

  function togglePlace(id: string): void {
    placeIds = placeIds.includes(id) ? placeIds.filter((p) => p !== id) : [...placeIds, id]
    edits.schedule()
  }

  // The reference budget: how many pictures the engine is given for this one. "light" sends one
  // image per character. It is saved at once (the edits waiting go first), not with the typing.
  const needed = $derived(info.needed ?? null)
  const limit = $derived(info.limit ?? null)
  const light = $derived(info.reference_detail === 'light')
  const overBudget = $derived(needed !== null && limit !== null && needed > limit)
  const setDetail = (detail: 'full' | 'light') =>
    act.run(async () => {
      if (!(await flush())) return
      const next = await api.put<IllustrationsView>(`${base}/illustrations/${encodeURIComponent(info.id)}`, { reference_detail: detail })
      onview(next)
      if (next.book) onbook(next.book)
    })

  const nameOf = (id: string) => characters.find((c) => c.id === id)?.name ?? id
  const outfitsOf = (id: string) => Object.keys(characters.find((c) => c.id === id)?.outfits ?? {})
  const absent = $derived(characters.filter((c) => !cast.some((m) => m.character_id === c.id)))
  const disabled = $derived(readOnly || act.working)
</script>

<section class="detail card" aria-label="{info.name} in detail">
  <header>
    <h2>{info.name}</h2>
    {#if info.status === 'stale'}<span class="badge stale">Out of date</span>{/if}
    {#if info.status === 'accepted'}<span class="badge">Accepted as is</span>{/if}
    <span class="grow"></span>
    <span class="muted save" aria-live="polite">
      {#if $editState === 'saving'}Saving…{:else if $editState === 'unsaved'}Unsaved changes{:else if $editState === 'error'}Could not save: {$editError}{/if}
    </span>
    <button type="button" class="btn small" onclick={onclose}>Close</button>
  </header>

  {#if act.error}<div class="banner error" role="alert">{act.error}</div>{/if}

  {#if info.status === 'stale'}
    <div class="banner warning stale-note">
      <span>{info.stale_reason ?? 'This picture was made before something it depends on changed.'}</span>
      <button type="button" class="btn small" disabled={disabled} onclick={accept}>Accept as is</button>
    </div>
    <p class="muted hint">Make new versions to replace it, or accept it as it is. Accepting holds only for this picture, as things are now.</p>
    {#each blamed as subject (subject.id)}
      <p class="hint">
        <a href={hrefFor({ name: 'book', id: bookId, step: subject.step as Step, focus: subject.focus })}>Open {subject.name} in {subject.label}</a>
        to make the look again or keep the old one.
      </p>
    {/each}
  {/if}

  <div class="block">
    <div class="row">
      <h3>Versions</h3>
      <button type="button" class="btn small" disabled={disabled || making !== null} onclick={more}>Generate more</button>
      {#if making}
        <span class="muted" role="status">Making more versions: {making.done} of {making.total} done</span>
      {/if}
    </div>
    {#if list}
      <CandidateGrid
        {bookId}
        candidates={list.candidates}
        selectedId={list.selected}
        label="version"
        {disabled}
        size={220}
        staleBadges={false}
        onselect={choose}
      />
    {/if}
    {#if notice}
      <p class="toast">
        {notice}
        {#if undoable}<button type="button" class="btn small quiet" {disabled} onclick={undo}>Undo</button>{/if}
      </p>
    {/if}
  </div>

  <div class="block">
    <h3>The scene</h3>
    <div class="field">
      <label for="scene-{info.id}">Scene description</label>
      <textarea
        id="scene-{info.id}"
        class="textarea"
        rows="3"
        bind:value={description}
        disabled={readOnly}
        aria-invalid={descriptionMissing}
        oninput={() => edits.schedule()}
      ></textarea>
      {#if descriptionMissing}<p class="error">A picture needs a scene description.</p>{/if}
      <p class="muted hint">In English. Changing this makes this picture out of date, and only this one.</p>
    </div>
    <fieldset class="cast" disabled={readOnly}>
      <legend>Who and what is in it</legend>
      {#each cast as member, i (member.character_id + i)}
        <div class="member">
          <strong>{nameOf(member.character_id)}</strong>
          <Select
            id="{uid}-outfit-{i}"
            ariaLabel="Outfit of {nameOf(member.character_id)}"
            value={member.outfit}
            options={[
              ...outfitsOf(member.character_id).map((outfit) => ({ value: outfit, label: outfit })),
              ...(outfitsOf(member.character_id).includes(member.outfit) ? [] : [{ value: member.outfit, label: member.outfit }]),
            ]}
            onchange={(outfit) => setOutfit(i, outfit)}
          />
          <button type="button" class="btn small quiet" aria-label="Take {nameOf(member.character_id)} out of this picture" onclick={() => removeMember(i)}>Remove</button>
        </div>
      {:else}
        <p class="muted">Nobody. The picture shows no character from the book.</p>
      {/each}
      {#if absent.length > 0}
        <div class="member add">
          <Select
            id="{uid}-add-character"
            ariaLabel="Add a character to this picture"
            bind:value={adding}
            options={[{ value: '', label: 'Add a character…' }, ...absent.map((c) => ({ value: c.id, label: c.name }))]}
            onchange={(characterId) => {
              addMember(characterId)
              adding = '' // the box says "Add a character…" again
            }}
          />
        </div>
      {/if}
      {#if places.length > 0 || removedPlaces.length > 0}
        <div class="things" role="group" aria-labelledby="things-{info.id}">
          <span id="things-{info.id}" class="muted label">Places and things</span>
          {#each places as place (place.id)}
            <button type="button" class="chip" aria-pressed={placeIds.includes(place.id)} onclick={() => togglePlace(place.id)}>
              {place.name}
            </button>
          {/each}
          {#each removedPlaces as id (id)}
            <button type="button" class="chip" aria-pressed="true" onclick={() => togglePlace(id)}>{id} (removed)</button>
          {/each}
        </div>
      {/if}
    </fieldset>
    {#if needed !== null}
      {#if overBudget}
        <div class="banner warning budget" role="alert">
          <strong>Uses {needed} of {limit} reference images</strong>
          <span>
            The picture engine takes {limit}, so this picture cannot be made as it is.
            {#if light}
              Take a character, place or thing out of this picture.
            {:else if cast.length > 0}
              Use one image per character, or take a character, place or thing out of this picture.
            {:else}
              Take a place or thing out of this picture.
            {/if}
          </span>
          {#if !light && cast.length > 0}
            <button type="button" class="btn small" {disabled} onclick={() => setDetail('light')}>Use one image per character for this picture</button>
          {/if}
        </div>
      {:else}
        <p class="muted budget-line">
          <span>{limit === null ? `Uses ${needed} reference images` : `Uses ${needed} of ${limit} reference images`}</span>
          {#if light}<span>Using one image per character for this picture.</span>{/if}
        </p>
      {/if}
      {#if light}
        <p class="budget-line">
          <button type="button" class="btn small quiet" {disabled} onclick={() => setDetail('full')}>Use all the images of each character again</button>
        </p>
      {/if}
    {/if}
  </div>
</section>

<style>
  .detail {
    padding: 1rem 1.25rem 1.25rem;
    display: grid;
    gap: 1rem;
  }
  header {
    display: flex;
    align-items: center;
    gap: 0.75rem;
  }
  h2,
  h3 {
    margin: 0;
  }
  .grow {
    flex: 1;
  }
  .save {
    font-size: 0.85rem;
  }
  .block {
    display: grid;
    gap: 0.6rem;
  }
  .row {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    flex-wrap: wrap;
  }
  .stale-note {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 1rem;
  }
  .hint {
    margin: 0;
    font-size: 0.85rem;
  }
  .field {
    display: grid;
    gap: 0.25rem;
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
  .cast {
    border: 1px solid var(--border);
    border-radius: var(--radius-s);
    display: grid;
    gap: 0.5rem;
    padding: 0.6rem 0.9rem 0.8rem;
  }
  legend {
    font-weight: 600;
    padding: 0 0.3rem;
  }
  .member {
    display: grid;
    grid-template-columns: 8rem minmax(0, 14rem) auto;
    gap: 0.6rem;
    align-items: center;
  }
  .things {
    display: flex;
    flex-wrap: wrap;
    gap: var(--space-2);
    padding-top: var(--space-1);
  }
  .things .label {
    font-size: 0.85rem;
    flex-basis: 100%;
  }
  .chip {
    padding: 0.3rem 0.8rem;
    border-radius: 999px;
    border: 1px solid var(--input-border);
    background: var(--surface);
    color: var(--text);
    cursor: pointer;
  }
  .chip[aria-pressed='true'] {
    background: var(--accent-soft);
    border-color: var(--accent);
    color: var(--accent);
    font-weight: 600;
  }
  .chip:disabled {
    cursor: not-allowed;
  }
  .budget {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--space-2) var(--space-3);
  }
  .budget-line {
    margin: 0;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--space-2) var(--space-3);
    font-size: 0.9rem;
  }
  .member.add {
    grid-template-columns: minmax(0, 14rem);
  }
  .toast {
    margin: 0;
    display: flex;
    align-items: center;
    gap: 0.6rem;
    padding: 0.4rem 0.8rem;
    border-radius: var(--radius-s);
    background: var(--surface-2);
    width: fit-content;
  }
</style>
