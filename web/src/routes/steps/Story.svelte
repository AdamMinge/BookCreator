<script lang="ts">
  import { onDestroy } from 'svelte'
  import { get } from 'svelte/store'
  import FormField from '../../components/FormField.svelte'
  import MainCharacters from '../../components/MainCharacters.svelte'
  import RevisionHistory from '../../components/RevisionHistory.svelte'
  import SaveState from '../../components/SaveState.svelte'
  import Select from '../../components/Select.svelte'
  import StepFooter, { type FooterAction } from '../../components/StepFooter.svelte'
  import StepHeader from '../../components/StepHeader.svelte'
  import StoryCast from '../../components/StoryCast.svelte'
  import StoryModelMissing, { STORY_MODEL_MISSING } from '../../components/StoryModelMissing.svelte'
  import { createAction } from '../../lib/action.svelte'
  import { api } from '../../lib/api'
  import { createAutosave, type SaveState as SaveStateName } from '../../lib/autosave'
  import { message } from '../../lib/errors'
  import { isLive, lastFailure, runKey, runsFor } from '../../lib/stepRuns'
  import { continueTo } from '../../lib/steps'
  import { createViewSync } from '../../lib/viewSync'
  import { waitWords } from '../../lib/activity'
  import type { BookPayload, CardHolder, Character, JobRun, StoryDraft, StoryInputs, StoryView } from '../../lib/types'

  let {
    bookId,
    book,
    runs,
    onbook,
  }: { bookId: string; book: BookPayload; runs: JobRun[]; onbook: (payload: BookPayload) => void } = $props()

  const base = $derived(`/books/${encodeURIComponent(bookId)}`)
  const readOnly = $derived(book.read_only)
  const mine = $derived(runsFor(runs, 'story'))
  const generating = $derived(isLive(mine))
  // the part of the story the live run is writing, when it is written in parts, and the words
  // of the answer written so far (a story model on this computer reports them)
  const part = $derived(mine.findLast((r) => r.state === 'running' && r.progress)?.progress ?? null)
  // The story waits for the graphics card: behind a picture run of this book in its queue, or
  // (the run says so, and what holds the card) for another book's pictures or story. The graphics
  // card does one at a time.
  const picturesFirst = $derived(
    mine.some((r) => r.state === 'pending') &&
      !mine.some((r) => r.state === 'running') &&
      runs.some((r) => r.kind === 'images' && (r.state === 'running' || r.state === 'pending')),
  )
  // what the run waits for: what holds the graphics card (null when it does not wait)
  const waiting = $derived<CardHolder | null>(picturesFirst ? 'pictures' : (part?.waiting ?? null))
  // a book not in English has its text checked for language once it is written
  const checksLanguage = $derived(book.spec.language.toLowerCase().split(/[-_]/)[0] !== 'en')
  const failure = $derived(lastFailure(mine))
  const locked = $derived(readOnly || generating)

  let view = $state<StoryView | null>(null)
  let draft = $state<StoryDraft | null>(null)
  let loadError = $state<string | null>(null)
  const act = createAction()
  // Nothing is edited while an action runs: it starts from what was saved, and its answer replaces it.
  const frozen = $derived(locked || act.working)

  // The premise form: lists are typed one per line and kept as text until they are saved.
  // svelte-ignore state_referenced_locally
  let inputs = $state(toForm(book.spec.story))
  // svelte-ignore state_referenced_locally
  let savedInputs = $state(JSON.stringify(ownInputs(book.spec.story)))

  // The genre is set in the book settings; this form neither shows nor sends it (the server keeps it).
  type OwnInputs = Omit<StoryInputs, 'genre'>
  function ownInputs({ genre: _genre, ...own }: StoryInputs): OwnInputs {
    return own
  }

  function toForm(story: StoryInputs) {
    return {
      premise: story.premise,
      tone: story.tone,
      themes: story.themes.join('\n'),
      mustInclude: story.must_include.join('\n'),
      avoid: story.avoid.join('\n'),
    }
  }
  const lines = (text: string) =>
    text
      .split('\n')
      .map((l) => l.trim())
      .filter(Boolean)
  const toInputs = (): OwnInputs => ({
    premise: inputs.premise,
    tone: inputs.tone,
    themes: lines(inputs.themes),
    must_include: lines(inputs.mustInclude),
    avoid: lines(inputs.avoid),
  })

  const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value))

  let savedDraft = ''

  /** Take the server's whole view, the draft on screen too. */
  function adopt(next: StoryView): void {
    view = next
    draft = next.draft ? clone(next.draft) : null
    savedDraft = JSON.stringify(draft)
    storySave.reset()
  }

  // Text the author is typing, or that is being saved, always wins over a load: only the labels
  // follow, and the answer of a save that is out is still taken (its text is not lost).
  const editing = () => get(storySave.state) !== 'saved'
  const sync = createViewSync<StoryView>({
    fetch: () => api.get<StoryView>(`${base}/story`),
    keep: editing,
    take: (next, how) => {
      if (how === 'load') loadError = null
      if (how === 'load' && editing()) view = { ...next, draft: view?.draft ?? next.draft }
      else adopt(next)
    },
    fail: (e) => (loadError = message(e, 'Could not load the story.')),
  })
  const load = sync.load

  // A finished run changes the draft, so it is fetched again; the same after the book changes
  // under us (reloaded from disk).
  const key = $derived(runKey(mine))
  $effect(() => {
    key
    void load()
  })

  const inputsSave = createAutosave(async () => {
    const next = toInputs()
    if (JSON.stringify(next) === savedInputs) return
    onbook(await api.put<BookPayload>(`${base}/story-inputs`, next))
    savedInputs = JSON.stringify(next)
  })

  const storySave = createAutosave(async () => {
    if (!draft || JSON.stringify(draft) === savedDraft) return
    const sent = JSON.stringify(draft)
    const save = sync.saving()
    const next = await api.put<StoryView>(`${base}/story`, draft)
    if (!save.isCurrent()) return // the screen has taken a newer whole view since: this answer is old
    savedDraft = sent
    // what is on screen stays (the author may have typed more); only the labels follow
    sync.answered() // loads that started before this answer are older than it
    view = { ...next, draft: view?.draft ?? next.draft }
    onbook(next.book)
  })

  onDestroy(() => {
    void inputsSave.flush()
    void storySave.flush()
    inputsSave.destroy()
    storySave.destroy()
  })

  const inputsState = inputsSave.state
  const storyState = storySave.state
  const inputsError = inputsSave.error
  const storyError = storySave.error
  const rank: SaveStateName[] = ['error', 'saving', 'unsaved', 'saved']
  const overall = $derived(rank.find((s) => s === $inputsState || s === $storyState) ?? 'saved')
  const overallError = $derived($inputsError ?? $storyError)

  /** Save what is waiting (the premise, the draft). Throws, with the reason, if that failed. */
  async function saved(): Promise<void> {
    for (const save of [inputsSave, storySave]) {
      if (get(save.state) === 'error') save.schedule() // try the failed edit again
      await save.flush()
      if (get(save.state) === 'error') throw new Error(`Your last edit could not be saved: ${get(save.error) ?? 'unknown problem'}`)
    }
  }

  /** Run an action from what is saved: an edit still waiting is saved first. */
  const attempt = <T,>(work: () => Promise<T>): Promise<T | undefined> =>
    act.run(async () => {
      await saved()
      return work()
    })

  const start = (path: string) => () => attempt(() => api.post(`${base}/${path}`))
  // A main character typed but not added yet is meant for the story: it is added first.
  let mainCharacters = $state<MainCharacters>()
  const startWithCast = (path: string) => async () => {
    if (await (mainCharacters?.add() ?? true)) await start(path)()
  }
  const makeOutline = startWithCast('story/outline')
  const writeStory = startWithCast('story/write')
  const findCast = start('story/cast')

  const approve = () =>
    attempt(async () => {
      const next = await sync.action(api.post<StoryView>(`${base}/story/approve`), (r) => r)
      onbook(next.book)
    })

  const restore = (rev: string) =>
    attempt(async () => {
      const next = await sync.action(api.post<StoryView>(`${base}/story/restore`, { rev }), (r) => r)
      onbook(next.book)
    })

  function addLine(beat: StoryDraft['beats'][number]): void {
    const speaker = book.spec.characters[0]?.id
    if (!speaker) return
    beat.lines.push({ speaker, text: '' })
    storySave.schedule()
  }

  function removeLine(beat: StoryDraft['beats'][number], index: number): void {
    beat.lines.splice(index, 1)
    storySave.schedule()
  }

  /** `grandma-rose` becomes `Grandma rose`: the id's slug is the same again once it is a name. */
  const nameFromId = (id: string) => id.replace(/-+/g, ' ').replace(/^./, (c) => c.toUpperCase())

  const addCharacter = (fields: { name: string; kind: string; role: string; description: string }) =>
    attempt(async () => {
      const payload = await api.post<BookPayload>(`${base}/characters`, fields)
      onbook(payload)
      sync.answered() // a load that started before the character was added is out of date
      await load()
    })

  const addSuggestion = (c: Character) =>
    addCharacter({ name: c.name, kind: c.kind, role: c.role, description: c.description })
  const addMissing = (id: string) =>
    addCharacter({ name: nameFromId(id), kind: 'human', role: '', description: '' })

  const summaryOf = (id: string) => draft?.outline.beats.find((b) => b.id === id)?.summary ?? id
  const hasOutline = $derived((draft?.outline.beats.length ?? 0) > 0)
  const hasStory = $derived((draft?.beats.length ?? 0) > 0)
  // parts of the story the language check could not check: their text is as first written
  const unchecked = $derived(hasStory ? (draft?.unchecked_language_parts ?? 0) : 0)
  const suggested = $derived(view?.suggested_characters ?? [])
  const missing = $derived(view?.missing_characters ?? [])
  const speakers = $derived(book.spec.characters)
  const foundIds = $derived(new Set((draft?.found_characters ?? []).map((c) => c.id)))
  const own = $derived(book.spec.characters.filter((c) => !foundIds.has(c.id)))
  // A picture book's dialogue is in its prose; only comics, and older picture books, have lines apart.
  const hasLines = $derived(book.spec.format.kind === 'comic' || (draft?.beats.some((b) => b.lines.length > 0) ?? false))
  /** Rows that show a whole beat's text, within reason. */
  const rowsFor = (text: string) => Math.min(14, Math.max(3, text.split('\n').reduce((n, p) => n + Math.ceil((p.length + 1) / 95), 0) + 1))

  // One primary: the next thing to do. The others stay at hand as secondary buttons.
  const busy = $derived(locked || act.working)
  const approved = $derived(view?.approval.status === 'approved')
  // Without the engine or a story model nothing can be written: the note above says why.
  const noModel = $derived(!!view?.story_model_missing && !readOnly)
  const why = $derived(noModel ? STORY_MODEL_MISSING : undefined)
  const outlineButton = $derived<FooterAction>({ label: 'Generate outline', onclick: makeOutline, disabled: busy || noModel, describedBy: why })
  const writeButton = $derived<FooterAction>({ label: 'Write story', onclick: writeStory, disabled: busy || !hasOutline || noModel, describedBy: why })
  const approveButton = $derived<FooterAction>({ label: 'Approve story', onclick: approve, disabled: busy || !hasStory })
  const footer = $derived.by(() => {
    if (approved) return { primary: continueTo(bookId, 'story'), secondary: [outlineButton, writeButton] }
    if (hasStory) return { primary: approveButton, secondary: [outlineButton, writeButton] }
    if (hasOutline) return { primary: writeButton, secondary: [outlineButton, approveButton] }
    return { primary: outlineButton, secondary: [writeButton, approveButton] }
  })
</script>

<section class="story">
  <StepHeader title="Story">
    {#snippet intro()}
      Describe the idea, make an outline, then write the story and approve it. The characters and places that matter are then listed for you, without pictures. You can change anything, and every version is kept.
    {/snippet}
    {#snippet tools()}<SaveState state={readOnly ? 'saved' : overall} message={overallError} />{/snippet}
  </StepHeader>

  {#if noModel}<StoryModelMissing actions="Generate outline and Write story" writer={book.spec.generation.story_writer} />{/if}
  {#if loadError}<div class="banner error" role="alert">{loadError}</div>{/if}
  {#if act.error}<div class="banner error" role="alert">{act.error}</div>{/if}
  {#if failure && !generating}
    <div class="banner error" role="alert">
      The last try did not work: {failure} Your current draft was kept.
    </div>
  {/if}
  {#if generating}
    <p class="banner" role="status" aria-label="Story progress">
      {#if waiting}{waitWords(waiting)}…{:else if part?.phase === 'language' && part.parts}Checking the language, part {part.part} of {part.parts}…{:else if part?.phase === 'cast'}Listing the characters and places of the story…{:else if part?.parts}Writing part {part.part} of {part.parts}…{:else}Working on the story…{/if}
      {#if !waiting && part?.words}{part.words} words written.{/if}
      You can keep looking around; the text appears when it is ready.
    </p>
  {/if}

  <form class="card idea" oninput={() => inputsSave.schedule()} onsubmit={(e) => e.preventDefault()}>
    <h2>The idea</h2>
    <fieldset disabled={readOnly || act.working}>
      <div class="grid">
        <FormField label="Premise" id="s-premise" hint="What the story is about, in a few sentences.">
          {#snippet children({ id, describedby })}
            <textarea {id} class="textarea" rows="3" bind:value={inputs.premise} aria-describedby={describedby}></textarea>
          {/snippet}
        </FormField>
        <FormField label="Tone" id="s-tone" hint="For example gentle, funny, adventurous.">
          {#snippet children({ id, describedby })}
            <input {id} class="input" bind:value={inputs.tone} aria-describedby={describedby} />
          {/snippet}
        </FormField>
        <FormField label="Themes, one per line" id="s-themes">
          {#snippet children({ id })}
            <textarea {id} class="textarea" rows="3" bind:value={inputs.themes}></textarea>
          {/snippet}
        </FormField>
        <FormField label="Must include, one per line" id="s-must">
          {#snippet children({ id })}
            <textarea {id} class="textarea" rows="3" bind:value={inputs.mustInclude}></textarea>
          {/snippet}
        </FormField>
        <FormField label="Avoid, one per line" id="s-avoid">
          {#snippet children({ id })}
            <textarea {id} class="textarea" rows="3" bind:value={inputs.avoid}></textarea>
          {/snippet}
        </FormField>
      </div>
    </fieldset>
  </form>

  <MainCharacters bind:this={mainCharacters} {book} characters={own} written={hasStory} disabled={busy} {onbook} />

  {#if hasOutline}
    <p class="muted note">Making a new outline or story starts a new draft; the current one stays in the history.</p>
  {/if}
  {#if checksLanguage}
    <p class="muted note">The text is checked for language once it is written. A read-through is still a good idea.</p>
  {/if}
  {#if unchecked > 0}
    <p class="banner warning">
      {unchecked === 1 ? '1 part' : `${unchecked} parts`} could not be checked for language. Read {unchecked === 1 ? 'it' : 'them'} through with care.
    </p>
  {/if}

  {#if draft && hasStory}
    <StoryCast {book} {draft} disabled={busy || noModel} describedBy={why} onfind={findCast} />
  {/if}

  {#if draft}
    <div class="card outline">
      <h2>Outline</h2>
      {#if draft.outline.title_suggestion}
        <p>Suggested title: <strong>{draft.outline.title_suggestion}</strong> <span class="muted">(your book's title is not changed)</span></p>
      {/if}
      <ol class="beats-outline">
        {#each draft.outline.beats as beat, i (beat.id)}
          <li>
            <input
              class="input"
              aria-label="Outline, beat {i + 1}"
              bind:value={beat.summary}
              disabled={frozen}
              oninput={() => storySave.schedule()}
            />
          </li>
        {/each}
      </ol>
    </div>

    {#if hasStory}
      <div class="beats">
        <h2>Story</h2>
        {#each draft.beats as beat, i (beat.id)}
          <article class="card beat" aria-label="Beat {i + 1}">
            <h3>{i + 1}. {summaryOf(beat.id)}</h3>
            <FormField label="Narration, beat {i + 1}" id="n-{beat.id}">
              {#snippet children({ id })}
                <textarea
                  {id}
                  class="textarea"
                  rows={rowsFor(beat.narration)}
                  bind:value={beat.narration}
                  disabled={frozen}
                  aria-label="Narration, beat {i + 1}"
                  oninput={() => storySave.schedule()}
                ></textarea>
              {/snippet}
            </FormField>
            {#if hasLines}
            <div class="lines">
              {#each beat.lines as line, j (j)}
                <div class="line">
                  <Select
                    id="speaker-{i}-{j}"
                    ariaLabel="Speaker, beat {i + 1} line {j + 1}"
                    bind:value={line.speaker}
                    disabled={frozen}
                    options={[
                      ...speakers.map((c) => ({ value: c.id, label: c.name })),
                      ...(speakers.some((c) => c.id === line.speaker) ? [] : [{ value: line.speaker, label: `${line.speaker} (not in Characters)` }]),
                    ]}
                    onchange={() => storySave.schedule()}
                  />
                  <input
                    class="input"
                    aria-label="Line {j + 1} text, beat {i + 1}"
                    bind:value={line.text}
                    disabled={frozen}
                    oninput={() => storySave.schedule()}
                  />
                  <button type="button" class="btn small quiet" aria-label="Remove line {j + 1} of beat {i + 1}" disabled={frozen} onclick={() => removeLine(beat, j)}>
                    Remove
                  </button>
                </div>
              {/each}
              <button type="button" class="btn small" disabled={frozen || speakers.length === 0} onclick={() => addLine(beat)}>
                Add a line
              </button>
            </div>
            {/if}
            <FormField label="What happens in the picture (English), beat {i + 1}" id="a-{beat.id}" hint="Used to describe the picture, so it is always in English.">
              {#snippet children({ id, describedby })}
                <textarea
                  {id}
                  class="textarea"
                  rows="2"
                  bind:value={beat.action}
                  disabled={frozen}
                  aria-describedby={describedby}
                  oninput={() => storySave.schedule()}
                ></textarea>
              {/snippet}
            </FormField>
          </article>
        {/each}
      </div>
    {/if}
  {/if}

  {#if suggested.length > 0 || missing.length > 0}
    <section class="card suggestions" aria-label="Suggested characters">
      <h2>Suggested characters</h2>
      <p class="muted">The story would like these characters. Nothing is added until you say so.</p>
      <ul>
        {#each suggested as c (c.id)}
          <li>
            <span><strong>{c.name}</strong> <span class="muted">{c.kind}{c.description ? `: ${c.description}` : ''}</span></span>
            <button type="button" class="btn small" aria-label="Add {c.name} to Characters" disabled={readOnly || act.working} onclick={() => addSuggestion(c)}>
              Add to Characters
            </button>
          </li>
        {/each}
        {#each missing as id (id)}
          <li>
            <span>The story uses <strong>{id}</strong>, who is not in Characters.</span>
            <button type="button" class="btn small" aria-label="Add {nameFromId(id)} to Characters" disabled={readOnly || act.working} onclick={() => addMissing(id)}>
              Add to Characters
            </button>
          </li>
        {/each}
      </ul>
      <a href="#/book/{encodeURIComponent(bookId)}/characters">Open Characters</a>
    </section>
  {/if}

  {#if view}
    <RevisionHistory revisions={view.revisions} label="Draft history" disabled={locked || act.working} onrestore={restore} />
  {/if}

  <StepFooter
    label="Approval"
    status={view?.approval.label ?? 'Not approved'}
    statusKind={approved ? 'done' : view?.approval.status === 'changes_not_approved' ? 'attention' : 'neutral'}
    primary={footer.primary}
    secondary={footer.secondary}
  />
</section>

<style>
  .story {
    display: grid;
    gap: 1.25rem;
  }
  .note {
    margin: 0;
  }
  .card {
    padding: 1rem 1.25rem;
    display: grid;
    gap: 0.75rem;
  }
  fieldset {
    border: 0;
    padding: 0;
    margin: 0;
    min-inline-size: 0;
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(17rem, 1fr));
    gap: 1rem 1.25rem;
  }
  .beats {
    display: grid;
    gap: 1rem;
  }
  .beats-outline {
    margin: 0;
    padding-left: 1.4rem;
    display: grid;
    gap: 0.4rem;
  }
  .line {
    display: grid;
    grid-template-columns: 10rem 1fr auto;
    gap: 0.5rem;
    margin-bottom: 0.4rem;
  }
  .lines {
    display: grid;
  }
  .lines > .btn {
    justify-self: start;
  }
  .suggestions ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 0.5rem;
  }
  .suggestions li {
    display: flex;
    justify-content: space-between;
    gap: 1rem;
    align-items: center;
  }
</style>
