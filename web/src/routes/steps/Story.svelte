<script lang="ts">
  import { onDestroy } from 'svelte'
  import { get } from 'svelte/store'
  import FormField from '../../components/FormField.svelte'
  import RevisionHistory from '../../components/RevisionHistory.svelte'
  import SaveState from '../../components/SaveState.svelte'
  import { api } from '../../lib/api'
  import { createAutosave, type SaveState as SaveStateName } from '../../lib/autosave'
  import { isLive, lastFailure, runKey, runsFor } from '../../lib/stepRuns'
  import type { BookPayload, Character, JobRun, StoryDraft, StoryInputs, StoryView } from '../../lib/types'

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
  const failure = $derived(lastFailure(mine))
  const locked = $derived(readOnly || generating)

  let view = $state<StoryView | null>(null)
  let draft = $state<StoryDraft | null>(null)
  let loadError = $state<string | null>(null)
  let error = $state<string | null>(null)
  let working = $state(false)
  // Nothing is edited while an action runs: it starts from what was saved, and its answer replaces it.
  const frozen = $derived(locked || working)

  // The premise form: lists are typed one per line and kept as text until they are saved.
  // svelte-ignore state_referenced_locally
  let inputs = $state(toForm(book.spec.story))
  // svelte-ignore state_referenced_locally
  let savedInputs = $state(JSON.stringify(book.spec.story))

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
  const toInputs = (): StoryInputs => ({
    premise: inputs.premise,
    tone: inputs.tone,
    themes: lines(inputs.themes),
    must_include: lines(inputs.mustInclude),
    avoid: lines(inputs.avoid),
  })

  const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value))

  // `epoch` is bumped each time the screen takes a whole view from the server; the answer to a save
  // that started before that is out of date and is ignored. A load is dropped when an answer to an
  // action was taken since it started, or when a newer load was started (the latest load wins).
  let epoch = 0
  let actionEpoch = 0
  let loadSeq = 0

  function adopt(next: StoryView, fromLoad = false): void {
    epoch += 1
    if (!fromLoad) actionEpoch += 1
    view = next
    draft = next.draft ? clone(next.draft) : null
    savedDraft = JSON.stringify(draft)
    storySave.reset()
  }
  let savedDraft = ''

  async function load(): Promise<void> {
    const mine = ++loadSeq
    const started = actionEpoch
    try {
      const next = await api.get<StoryView>(`${base}/story`)
      if (mine !== loadSeq || started !== actionEpoch) return // a newer load, or an action, got there first
      if (['unsaved', 'error'].includes(get(storySave.state))) {
        // an edit not sent yet (or refused): what is on screen stays, only the labels follow.
        // (An edit already in flight is not kept: the server's later view wins, as before.)
        epoch += 1
        view = { ...next, draft: view?.draft ?? next.draft }
      } else adopt(next, true)
      loadError = null
    } catch (e) {
      if (mine !== loadSeq) return // an answer to an older request is not news
      loadError = e instanceof Error ? e.message : 'Could not load the story.'
    }
  }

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
    const started = epoch
    const next = await api.put<StoryView>(`${base}/story`, draft)
    if (started !== epoch) return // the screen has taken a newer view since: this answer is old
    savedDraft = sent
    // what is on screen stays (the author may have typed more); only the labels follow
    actionEpoch += 1 // loads that started before this answer are older than it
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

  /** Save what is waiting (the premise, the draft). False, with the reason shown, if that failed. */
  async function saved(): Promise<boolean> {
    for (const save of [inputsSave, storySave]) {
      if (get(save.state) === 'error') save.schedule() // try the failed edit again
      await save.flush()
      if (get(save.state) === 'error') {
        error = `Your last edit could not be saved: ${get(save.error) ?? 'unknown problem'}`
        return false
      }
    }
    return true
  }

  async function attempt<T>(work: () => Promise<T>): Promise<T | undefined> {
    error = null
    working = true
    try {
      if (!(await saved())) return undefined
      return await work()
    } catch (e) {
      error = e instanceof Error ? e.message : 'That did not work.'
      return undefined
    } finally {
      working = false
    }
  }

  const start = (path: string) => () => attempt(() => api.post(`${base}/${path}`))
  const makeOutline = start('story/outline')
  const writeStory = start('story/write')

  const approve = () =>
    attempt(async () => {
      const next = await api.post<StoryView>(`${base}/story/approve`)
      actionEpoch += 1
      view = next
      onbook(next.book)
      void load() // settle on what the server knows now
    })

  const restore = (rev: string) =>
    attempt(async () => {
      const next = await api.post<StoryView>(`${base}/story/restore`, { rev })
      adopt(next)
      onbook(next.book)
      void load() // settle on what the server knows now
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
      await load()
    })

  const addSuggestion = (c: Character) =>
    addCharacter({ name: c.name, kind: c.kind, role: c.role, description: c.description })
  const addMissing = (id: string) =>
    addCharacter({ name: nameFromId(id), kind: 'human', role: '', description: '' })

  const summaryOf = (id: string) => draft?.outline.beats.find((b) => b.id === id)?.summary ?? id
  const hasOutline = $derived((draft?.outline.beats.length ?? 0) > 0)
  const hasStory = $derived((draft?.beats.length ?? 0) > 0)
  const suggested = $derived(view?.suggested_characters ?? [])
  const missing = $derived(view?.missing_characters ?? [])
  const speakers = $derived(book.spec.characters)
</script>

<section class="story">
  <header>
    <div>
      <h1>Story</h1>
      <p class="muted">Describe the idea, make an outline, then write the story. You can change anything, and every version is kept.</p>
    </div>
    <SaveState state={readOnly ? 'saved' : overall} message={overallError} />
  </header>

  {#if loadError}<div class="banner error" role="alert">{loadError}</div>{/if}
  {#if error}<div class="banner error" role="alert">{error}</div>{/if}
  {#if failure && !generating}
    <div class="banner error" role="alert">
      The last try did not work: {failure} Your current draft was kept.
    </div>
  {/if}
  {#if generating}
    <p class="banner" role="status" aria-label="Story progress">Working on the story… You can keep looking around; the text appears when it is ready.</p>
  {/if}

  <form class="card idea" oninput={() => inputsSave.schedule()} onsubmit={(e) => e.preventDefault()}>
    <h2>The idea</h2>
    <fieldset disabled={readOnly || working}>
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

  <div class="actions">
    <button type="button" class="btn primary" disabled={locked || working} onclick={makeOutline}>Generate outline</button>
    <button type="button" class="btn primary" disabled={locked || working || !hasOutline} onclick={writeStory}>Write story</button>
    {#if hasOutline}
      <span class="muted">Making a new outline or story starts a new draft; the current one stays in the history.</span>
    {/if}
  </div>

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
                  rows="3"
                  bind:value={beat.narration}
                  disabled={frozen}
                  aria-label="Narration, beat {i + 1}"
                  oninput={() => storySave.schedule()}
                ></textarea>
              {/snippet}
            </FormField>
            <div class="lines">
              {#each beat.lines as line, j (j)}
                <div class="line">
                  <select
                    class="select"
                    aria-label="Speaker, beat {i + 1} line {j + 1}"
                    bind:value={line.speaker}
                    disabled={frozen}
                    onchange={() => storySave.schedule()}
                  >
                    {#each speakers as c (c.id)}<option value={c.id}>{c.name}</option>{/each}
                    {#if !speakers.some((c) => c.id === line.speaker)}
                      <option value={line.speaker}>{line.speaker} (not in Characters)</option>
                    {/if}
                  </select>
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
            <button type="button" class="btn small" aria-label="Add {c.name} to Characters" disabled={readOnly || working} onclick={() => addSuggestion(c)}>
              Add to Characters
            </button>
          </li>
        {/each}
        {#each missing as id (id)}
          <li>
            <span>The story uses <strong>{id}</strong>, who is not in Characters.</span>
            <button type="button" class="btn small" aria-label="Add {nameFromId(id)} to Characters" disabled={readOnly || working} onclick={() => addMissing(id)}>
              Add to Characters
            </button>
          </li>
        {/each}
      </ul>
      <a href="#/book/{encodeURIComponent(bookId)}/characters">Open Characters</a>
    </section>
  {/if}

  <section class="card approval" aria-label="Approval">
    <div>
      <h2>Approval</h2>
      <p class="muted">Approving marks this version as the one to plan pages from. It never stops you from changing anything.</p>
    </div>
    {#if view}
      <span class="badge" class:done={view.approval.status === 'approved'} class:attention={view.approval.status === 'changes_not_approved'}>
        {view.approval.label}
      </span>
    {/if}
    <button type="button" class="btn primary" disabled={locked || working || !hasStory || view?.approval.status === 'approved'} onclick={approve}>
      Approve story
    </button>
  </section>

  {#if view}
    <RevisionHistory revisions={view.revisions} label="Draft history" disabled={locked || working} onrestore={restore} />
  {/if}
</section>

<style>
  .story {
    display: grid;
    gap: 1.25rem;
    max-width: 56rem;
  }
  header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 1rem;
  }
  h1 {
    margin-bottom: 0.25rem;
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
  .actions {
    display: flex;
    flex-wrap: wrap;
    gap: 0.75rem;
    align-items: center;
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
  .approval {
    grid-template-columns: 1fr auto auto;
    align-items: center;
  }
</style>
