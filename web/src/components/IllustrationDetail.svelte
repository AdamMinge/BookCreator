<script lang="ts">
  import { onDestroy } from 'svelte'
  import { get } from 'svelte/store'
  import { api } from '../lib/api'
  import { createAction } from '../lib/action.svelte'
  import { createAutosave } from '../lib/autosave'
  import { message } from '../lib/errors'
  import { isLive, runKey, runsFor } from '../lib/stepRuns'
  import { createViewSync } from '../lib/viewSync'
  import type {
    BookPayload,
    CandidateList,
    CastMember,
    Character,
    IllustrationInfo,
    IllustrationsView,
    JobRun,
  } from '../lib/types'
  import CandidateGrid from './CandidateGrid.svelte'

  let {
    bookId,
    info,
    characters,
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
    readOnly: boolean
    runs: JobRun[]
    onbook: (payload: BookPayload) => void
    /** An edit was saved: the whole list as the server now has it. */
    onview: (view: IllustrationsView) => void
    /** Something about this picture changed (a choice, an acceptance): fetch the list again. */
    onchanged: () => void
    /** The author wants more versions: the screen asks about the cost first. */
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
  let savedDescription = info.description
  // svelte-ignore state_referenced_locally
  let savedCast = JSON.stringify(info.cast)

  const descriptionMissing = $derived(description.trim() === '')

  const edits = createAutosave(async () => {
    if (description.trim() === '') return false // stays on screen until there is something to save
    const body: { description?: string; cast?: CastMember[] } = {}
    if (description !== savedDescription) body.description = description
    if (JSON.stringify(cast) !== savedCast) body.cast = cast
    if (Object.keys(body).length === 0) return
    const next = await api.put<IllustrationsView>(`${base}/illustrations/${encodeURIComponent(info.id)}`, body)
    savedDescription = description
    savedCast = JSON.stringify(cast)
    onview(next)
    if (next.book) onbook(next.book)
  })
  const editState = edits.state
  const editError = edits.error

  // The server's version arrives (after a reload, a replan): take it unless an edit is waiting.
  $effect(() => {
    const incoming = { description: info.description, cast: JSON.stringify(info.cast) }
    if (get(edits.state) !== 'saved') return
    if (incoming.description !== savedDescription || incoming.cast !== savedCast) {
      description = incoming.description
      cast = info.cast.map((m) => ({ ...m }))
      savedDescription = incoming.description
      savedCast = incoming.cast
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

  function addMember(characterId: string): void {
    const character = characters.find((c) => c.id === characterId)
    if (!character) return
    cast = [...cast, { character_id: character.id, outfit: character.default_outfit }]
    edits.schedule()
  }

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
      <legend>Who is in it</legend>
      {#each cast as member, i (member.character_id + i)}
        <div class="member">
          <strong>{nameOf(member.character_id)}</strong>
          <select
            class="select"
            aria-label="Outfit of {nameOf(member.character_id)}"
            value={member.outfit}
            onchange={(e) => setOutfit(i, e.currentTarget.value)}
          >
            {#each outfitsOf(member.character_id) as outfit (outfit)}<option value={outfit}>{outfit}</option>{/each}
            {#if !outfitsOf(member.character_id).includes(member.outfit)}<option value={member.outfit}>{member.outfit}</option>{/if}
          </select>
          <button type="button" class="btn small quiet" aria-label="Take {nameOf(member.character_id)} out of this picture" onclick={() => removeMember(i)}>Remove</button>
        </div>
      {:else}
        <p class="muted">Nobody. The picture shows no character from the book.</p>
      {/each}
      {#if absent.length > 0}
        <div class="member add">
          <select class="select" aria-label="Add a character to this picture" value="" onchange={(e) => { addMember(e.currentTarget.value); e.currentTarget.value = '' }}>
            <option value="">Add a character…</option>
            {#each absent as character (character.id)}<option value={character.id}>{character.name}</option>{/each}
          </select>
        </div>
      {/if}
    </fieldset>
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
    color: var(--danger);
    font-size: 0.9rem;
  }
  .cast {
    border: 1px solid var(--line);
    border-radius: var(--radius-sm);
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
  .member.add {
    grid-template-columns: minmax(0, 14rem);
  }
  .toast {
    margin: 0;
    display: flex;
    align-items: center;
    gap: 0.6rem;
    padding: 0.4rem 0.8rem;
    border-radius: var(--radius-sm);
    background: var(--surface-2);
    width: fit-content;
  }
</style>
