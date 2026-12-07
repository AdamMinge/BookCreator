<script lang="ts">
  import type { Snippet } from 'svelte'
  import { createAction } from '../lib/action.svelte'
  import { api, ApiError } from '../lib/api'
  import { message } from '../lib/errors'
  import { isLive, runKey, runsFor } from '../lib/stepRuns'
  import { findSubject, isApproved, lookStatus, subjectPath, subjectRunTarget } from '../lib/subjects'
  import type { BookPayload, CandidateList, JobRun } from '../lib/types'
  import { createViewSync } from '../lib/viewSync'
  import CandidateGrid from './CandidateGrid.svelte'

  // How a subject looks: its designs to choose from, then approval, which makes the chosen look
  // the one every picture is drawn from. Works for any subject; a character adds its views
  // (`views`), which approval also needs (`ready`).
  let {
    book,
    subjectId,
    flush,
    usedIn,
    runs,
    onbook,
    lead = false,
    ready = true,
    notReady = null,
    views,
  }: {
    book: BookPayload
    subjectId: string
    /** Wait for the card's saves to land; throws if one failed. Anything made or approved waits for it. */
    flush: () => Promise<void>
    /** The pictures the subject is in. */
    usedIn: string[]
    runs: JobRun[]
    onbook: (payload: BookPayload) => void
    /** This card has the screen's one primary action: its next step. */
    lead?: boolean
    /** What else approval needs is there (a character's views). */
    ready?: boolean
    /** Why approval has to wait, in words; null when it does not. */
    notReady?: string | null
    /** More pictures to choose between the design and the approval (a character's views). */
    views?: Snippet<[{ design: string | null; disabled: boolean; making: boolean }]>
  } = $props()

  const bookId = $derived(book.spec.id)
  const subject = $derived(findSubject(book, subjectId) ?? { id: subjectId, name: subjectId, type: 'character' as const })
  const name = $derived(subject.name)
  const status = $derived(lookStatus(book, subjectId))
  const approved = $derived(isApproved(status))
  const readOnly = $derived(book.read_only)
  const base = $derived(`/books/${encodeURIComponent(bookId)}`)
  const mine = $derived(subjectPath(bookId, subject))
  const target = $derived(`design/${subjectId}`)
  // A character is designed, then approved with its views; a place or a thing has one look.
  const noun = $derived(subject.type === 'place' ? 'look' : 'design')
  const heading = $derived(subject.type === 'place' ? 'Look' : 'Design')
  const approveWord = $derived(subject.type === 'place' ? 'Approve look' : 'Approve references')

  // svelte-ignore state_referenced_locally
  let designs = $state<CandidateList>({ target: `design/${subjectId}`, selected: null, candidates: [] })
  let notice = $state<string | null>(null)
  let undoable = $state(false)
  const act = createAction()

  // The runs of this subject, found by their target (never by their label: two characters can
  // share a name, and a label is for people).
  const making = $derived(isLive(runsFor(runs, subjectRunTarget(subject))))
  const progress = $derived(runKey(runs))
  const disabled = $derived(readOnly || act.working)

  // The latest refresh wins, and the answer to a choice wins over a refresh that started before it.
  const pictures = createViewSync<CandidateList>({
    fetch: () => api.get<CandidateList>(`${base}/candidates?target=${encodeURIComponent(target)}`),
    take: (next) => (designs = next),
    fail: (e) => (act.error = message(e, 'Could not load the pictures.')),
  })

  $effect(() => {
    progress
    subjectId
    void pictures.load()
  })

  const choose = (id: string) =>
    act.run(async () => {
      const payload = await pictures.action(api.post<BookPayload>(`${base}/select`, { target, candidate_id: id }), () => ({
        ...designs,
        selected: id,
      }))
      onbook(payload)
      notice = `Chose ${noun} ${designs.candidates.findIndex((c) => c.id === id) + 1}.`
      undoable = true
    })

  const undo = () =>
    act.run(async () => {
      onbook(await api.post<BookPayload>(`${base}/undo-selection`, { target }))
      pictures.answered() // a refresh that started before the undo is out of date
      notice = 'Choice undone.'
      undoable = false
      await pictures.load()
    })

  // Designs and approval are made from what the card has saved: an edit on its way (the
  // description saved when its box lost the focus to this button) lands first.
  const makeDesigns = () =>
    act.run(async () => {
      await flush()
      await api.post(`${mine}/designs`, {})
      notice = `Making ${noun}s. They appear here as they are done.`
      undoable = false
    })

  const approve = () =>
    act.run(async () => {
      await flush()
      try {
        onbook(await api.post<BookPayload>(`${mine}/approve`))
      } catch (e) {
        // With no approved look, there is no old look to keep: the only way on is new versions.
        if (e instanceof ApiError && e.code === 'made_from_old_inputs' && (status === 'missing' || status === undefined)) {
          throw new Error(
            `The chosen pictures of ${name} were made before ${name} or the art style last changed, so they are already out of date. To go on, make new versions.`,
          )
        }
        throw e
      }
      notice = `${name}'s look is approved.`
      undoable = false
    })

  // "Accept as is" for the look: the one approved before stays, as things are now.
  const keepOldLook = () =>
    act.run(async () => {
      await flush()
      onbook(await api.post<BookPayload>(`${base}/accept-stale`, { target: `references/${subjectId}` }))
      pictures.answered()
      notice = `${name}'s old look is kept as it is.`
      undoable = false
      void pictures.load()
    })

  const canApprove = $derived(designs.selected !== null && ready && !disabled)
  const pictureWord = (n: number) => `${n} ${n === 1 ? 'picture' : 'pictures'}`
  const usage = $derived(
    usedIn.length === 0
      ? null
      : status === 'missing' || status === undefined
        ? `${name} is in ${pictureWord(usedIn.length)}.`
        : `${name} is in ${pictureWord(usedIn.length)}. Approving a new look marks ${usedIn.length === 1 ? 'it' : 'them'} out of date.`,
  )
  const step = $derived(views ? 3 : 2)
</script>

<section class="look" aria-label="How {name} looks">
  {#if act.error}<div class="banner error" role="alert">{act.error}</div>{/if}

  <div class="block">
    <div class="row">
      <h4>1. {heading}</h4>
      <button
        type="button"
        class="btn small"
        class:primary={lead && designs.candidates.length === 0}
        disabled={disabled || making}
        onclick={makeDesigns}>Generate {noun}s</button
      >
      {#if making}<span class="muted" role="status">Making pictures…</span>{/if}
    </div>
    <CandidateGrid
      {bookId}
      candidates={designs.candidates}
      selectedId={designs.selected}
      label={noun}
      {disabled}
      staleBadges={status !== 'stale'}
      onselect={choose}
    />
  </div>

  {@render views?.({ design: designs.selected, disabled, making })}

  <div class="block">
    <div class="row">
      <h4>{step}. Approve</h4>
      <button
        type="button"
        class="btn small"
        class:primary={lead && !approved && canApprove}
        disabled={!canApprove}
        onclick={approve}>{approved ? 'Approve again' : approveWord}</button
      >
      {#if status === 'stale'}
        <button type="button" class="btn small" disabled={disabled || making} onclick={keepOldLook}>Keep the old look</button>
      {/if}
    </div>
    {#if status === 'stale'}
      <p class="muted">Keeping the old look accepts the look approved before as it is, as things are now. Approving new pictures replaces it.</p>
    {/if}
    {#if usage}<p class="muted">{usage}</p>{/if}
    {#if designs.selected === null}
      <p class="muted">{views ? notReady ?? 'Choose a design first.' : `Choose a ${noun} to approve it.`}</p>
    {:else if notReady}
      <p class="muted">{notReady}</p>
    {/if}
  </div>

  {#if notice}
    <p class="toast" role="status">
      {notice}
      {#if undoable}<button type="button" class="btn small quiet" {disabled} onclick={undo}>Undo</button>{/if}
    </p>
  {/if}
</section>

<style>
  .look {
    display: grid;
    gap: 1.25rem;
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
  h4 {
    margin: 0;
  }
  p {
    margin: 0;
  }
  .toast {
    display: flex;
    align-items: center;
    gap: 0.6rem;
    padding: 0.4rem 0.8rem;
    border-radius: var(--radius-sm);
    background: var(--surface-2);
    width: fit-content;
  }
</style>
