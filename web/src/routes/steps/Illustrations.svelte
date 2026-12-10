<script lang="ts">
  import { onDestroy } from 'svelte'
  import BatchConfirm from '../../components/BatchConfirm.svelte'
  import ContinuityView from '../../components/ContinuityView.svelte'
  import IllustrationCard from '../../components/IllustrationCard.svelte'
  import ReviewDrawer from '../../components/ReviewDrawer.svelte'
  import StaleBanner from '../../components/StaleBanner.svelte'
  import StepFooter, { type FooterAction } from '../../components/StepFooter.svelte'
  import StepHeader from '../../components/StepHeader.svelte'
  import { api, ApiError } from '../../lib/api'
  import { createAction } from '../../lib/action.svelte'
  import { message } from '../../lib/errors'
  import { isLive, pictureRuns, runKey, runsFor } from '../../lib/stepRuns'
  import { continueTo } from '../../lib/steps'
  import { allSubjects, findSubject, lookStatus } from '../../lib/subjects'
  import { createViewSync, settleLater } from '../../lib/viewSync'
  import type { BatchEstimate, BatchScope, BookPayload, IllustrationsView, JobRun } from '../../lib/types'

  let {
    bookId,
    book,
    runs,
    onbook,
    focus = null,
  }: { bookId: string; book: BookPayload; runs: JobRun[]; onbook: (payload: BookPayload) => void; focus?: string | null } = $props()

  const base = $derived(`/books/${encodeURIComponent(bookId)}`)
  const readOnly = $derived(book.read_only)
  const batch = $derived(runsFor(runs, 'illustrations').filter((r) => ['pending', 'running', 'paused'].includes(r.state)))
  const batching = $derived(isLive(batch))

  let view = $state<IllustrationsView | null>(null)
  let loadError = $state<string | null>(null)
  let openId = $state<string | null>(null)
  let continuity = $state(false)
  let confirm = $state<{ scope: BatchScope; skipPilot: boolean; estimate: BatchEstimate } | null>(null)
  let drawer = $state<{ flush: () => Promise<boolean> } | undefined>()
  const act = createAction()

  function adopt(next: IllustrationsView): void {
    view = next
    if (openId && !next.illustrations.some((i) => i.id === openId)) openId = null // replanned away
  }

  // With pictures arriving, an older load may answer after a newer one; the latest load wins, and
  // an answer to an action wins over a load that started before it.
  const sync = createViewSync<IllustrationsView>({
    fetch: () => api.get<IllustrationsView>(`${base}/illustrations`),
    take: (next, how) => {
      adopt(next)
      if (how === 'load') loadError = null
    },
    fail: (e) => (loadError = message(e, 'Could not load the illustrations.')),
  })
  const load = sync.load
  // An edit's answer (the whole list, from the picture's save) is taken at once; one load follows
  // shortly after the last one, to settle on what the server has now.
  const settle = settleLater(() => void load())
  onDestroy(() => settle.cancel())
  function tookView(next: IllustrationsView): void {
    sync.took(next)
    settle()
  }

  // Runs moving on, a new plan or story, and choices made elsewhere change what is shown.
  const key = $derived(
    `${runKey(pictureRuns(runs))}|${book.state.current.plan ?? ''}|${book.state.current.story ?? ''}|` +
      Object.entries(book.statuses.illustrations).map(([id, s]) => `${id}:${s}`).join(','),
  )
  $effect(() => {
    key
    void load()
  })

  // An issue link names a picture ("illustration/ill-2"): open it in the review.
  let focused: string | null = null
  $effect(() => {
    if (!focus) focused = null // the address let go of it: a link may ask for it again
    if (!focus || !view || focus === focused) return
    const id = focus.startsWith('illustration/') ? focus.slice('illustration/'.length) : null
    focused = focus
    if (id && view.illustrations.some((i) => i.id === id)) {
      openId = id // the review takes the focus itself, and gives it back when it closes
    }
  })

  /** An edit waiting in the open picture is saved before anything is made from it. */
  async function savedFirst(): Promise<boolean> {
    return drawer ? await drawer.flush() : true
  }

  async function ask(scope: BatchScope, ids?: string[], skipPilot = false): Promise<void> {
    if (!(await savedFirst())) return
    const estimate = await act.run(() =>
      api.post<BatchEstimate>(`${base}/illustrations/estimate`, scope === 'ids' ? { scope, ids } : { scope }),
    )
    if (estimate) confirm = { scope, skipPilot, estimate }
  }

  async function decided(choice: 'cancel' | 'go' | 'approve'): Promise<void> {
    const asked = confirm
    confirm = null
    if (!asked || choice === 'cancel') return
    const { estimate, scope, skipPilot } = asked
    // exactly what was shown: the count, the pictures, and the story and plan they came from
    const body = {
      ids: estimate.ids,
      story_revision: estimate.story_revision,
      plan_revision: estimate.plan_revision,
      versions: estimate.versions,
      approve: choice === 'approve',
    }
    let changed = null as ApiError | null
    const started = await act.run(async () => {
      try {
        if (scope === 'pilot') await api.post(`${base}/illustrations/pilot`, body)
        else if (scope === 'remaining') await api.post(`${base}/illustrations/remaining`, { ...body, skip_pilot: skipPilot })
        else await api.post(`${base}/illustrations/generate`, body)
        return true
      } catch (e) {
        if (!(e instanceof ApiError && e.code === 'estimate_changed')) throw e
        changed = e
        return false
      }
    })
    if (changed !== null) {
      // nothing was started or approved: show the new count and ask again
      const why = changed.message
      await ask(scope, scope === 'ids' ? estimate.ids : undefined, skipPilot)
      act.error = why
      return
    }
    if (started) await load()
  }

  async function markPilotOk(): Promise<void> {
    const next = await act.run(() => sync.action(api.post<IllustrationsView>(`${base}/illustrations/pilot-ok`), (r) => r))
    if (next?.book) onbook(next.book)
  }

  // "Keep all as they are": every out-of-date picture accepted as it is, in one request.
  const keepAll = () =>
    act.run(async () => {
      if (!(await savedFirst())) return
      const targets = staleIds.map((id) => `illustration/${id}`)
      onbook(await api.post<BookPayload>(`${base}/accept-stale`, { targets }))
      sync.answered() // a load that started before this is out of date
      await load()
    })

  const nameOf = (id: string) => findSubject(book, id)?.name ?? id

  const scenes = $derived((view?.illustrations ?? []).filter((i) => i.kind === 'scene'))
  const pilotMade = $derived((view?.pilot.ids.length ?? 0) > 0)
  const pilotOk = $derived(view?.pilot.ok ?? false)
  const left = $derived(view?.remaining.length ?? 0)
  // Once every picture has a version, the pilot is behind the book (for this plan): going back to a
  // character later marks pictures out of date, and the banner deals with those, not the pilot.
  const pilotOver = $derived(scenes.length > 0 && (view?.illustrations ?? []).every((i) => i.candidate_count > 0))
  const locked = $derived(readOnly || act.working || batching)
  const progress = $derived(batch.reduce((n, r) => n + r.done, 0))
  const total = $derived(batch.reduce((n, r) => n + r.total, 0))

  // Going back: the pictures that are out of date, and whose new look made them so.
  const staleBy = $derived(view?.stale_by ?? null)
  const staleIds = $derived(
    (view?.illustrations ?? [])
      .filter((i) => (staleBy ? Object.values(staleBy).some((ids) => ids.includes(i.id)) : i.status === 'stale'))
      .map((i) => i.id),
  )
  const subjects = $derived(Object.keys(staleBy ?? {}).filter((key) => key !== '_other'))
  const namedCount = $derived(staleIds.filter((id) => subjects.some((s) => staleBy?.[s]?.includes(id))).length)

  const all = $derived(view?.illustrations ?? [])
  // What the batch dialog needs to name the pictures that are over the reference budget, and to
  // know whether the engine's limit could be read at all (it is never said to fit when it could not).
  const names = $derived(Object.fromEntries(all.map((i) => [i.id, i.name])))
  const budgetKnown = $derived(
    !confirm || all.filter((i) => confirm?.estimate.ids.includes(i.id)).some((i) => i.limit !== null && i.limit !== undefined),
  )
  const chosenCount = $derived(all.filter((i) => i.status === 'fresh' || i.status === 'accepted').length)
  const needing = $derived(all.filter((i) => (i.status === 'missing' && i.candidate_count > 0) || i.status === 'stale').map((i) => i.id))
  const pilotNeeding = $derived(needing.filter((id) => view?.pilot.ids.includes(id)))
  const making = (id: string) => isLive(runsFor(runs, `illustration:${id}`))

  // Who and what the planned pictures show without an approved look: those pictures cannot be made yet.
  const noLook = $derived(
    allSubjects(book).filter((s) => (book.statuses.used_in?.[s.id]?.length ?? 0) > 0 && lookStatus(book, s.id) === 'missing'),
  )

  // One primary: the next thing to do. The rest stay at hand.
  const footer = $derived.by((): { primary: FooterAction; secondary: FooterAction[] } => {
    const review = (ids: string[]): FooterAction => ({ label: 'Review pictures →', onclick: () => (openId = ids[0]), disabled: ids.length === 0 })
    const pilotButton = { label: 'Generate pilot', onclick: () => ask('pilot'), disabled: locked || scenes.length === 0 }
    const okButton = { label: 'The pilot looks right', onclick: markPilotOk, disabled: locked }
    const allButton = { label: 'Generate all', onclick: () => ask('remaining'), disabled: locked || !pilotOk || left === 0 }
    const skipButton = { label: 'Skip the pilot…', onclick: () => ask('remaining', undefined, true), disabled: locked || left === 0 }
    if (all.length > 0 && chosenCount === all.length) return { primary: continueTo(bookId, 'illustrations'), secondary: [] }
    if (pilotOver) return { primary: review(needing), secondary: [] }
    if (!pilotMade) return { primary: pilotButton, secondary: [skipButton, allButton] }
    if (!pilotOk && pilotNeeding.length > 0) return { primary: review(pilotNeeding), secondary: [okButton, pilotButton, skipButton, allButton] }
    if (!pilotOk) return { primary: okButton, secondary: [pilotButton, skipButton, allButton] }
    if (left > 0) return { primary: allButton, secondary: [...(needing.length > 0 ? [review(needing)] : []), pilotButton] }
    if (needing.length > 0) return { primary: review(needing), secondary: [pilotButton, allButton] }
    return { primary: allButton, secondary: [pilotButton] }
  })
  const footerStatus = $derived(
    [
      `${chosenCount} of ${all.length} chosen`,
      ...(staleIds.length > 0 ? [`${staleIds.length} out of date`] : []),
      ...(pilotOk ? ['Pilot marked OK'] : []),
    ].join(' · '),
  )
</script>

<section class="illustrations">
  <StepHeader title="Illustrations">
    {#snippet intro()}
      Make the pictures, look at every version and choose the one you like. Nothing is chosen for you.
      Pictures are made on this computer.
    {/snippet}
    {#snippet tools()}
      <button type="button" class="btn" aria-pressed={continuity} onclick={() => (continuity = !continuity)}>Continuity view</button>
    {/snippet}
  </StepHeader>

  {#if loadError}<div class="banner error" role="alert">{loadError}</div>{/if}
  {#if act.error}<div class="banner error" role="alert">{act.error}</div>{/if}

  {#if view}
    {#if staleIds.length > 0}
      <StaleBanner
        total={staleIds.length}
        named={namedCount}
        names={subjects.map(nameOf)}
        disabled={locked}
        onredraw={() => ask('ids', staleIds)}
        onkeep={keepAll}
        onreview={() => (openId = staleIds[0])}
      />
    {/if}

    {#if noLook.length > 0}
      <p class="banner warning" aria-label="Looks needed">
        Pictures are drawn from approved looks. Still needed for
        {#each noLook as s, i (s.id)}{i === 0 ? '' : i === noLook.length - 1 ? ' and ' : ', '}<a href="#/book/{encodeURIComponent(bookId)}/{s.type}s?focus={encodeURIComponent(`${s.type}/${s.id}`)}">{s.name}</a>{/each}.
      </p>
    {/if}

    {#if scenes.length === 0}
      <p class="muted hint">
        No pictures to make yet. <a href="#/book/{encodeURIComponent(bookId)}/pages">Plan the pages</a> first.
      </p>
    {:else if !pilotMade}
      <p class="muted hint">
        Start with a pilot: a few pictures that show the characters in different scenes. Check that they look right before the whole book is made.
      </p>
    {:else if !pilotOk && !pilotOver}
      <p class="muted hint">Choose the picture you like for each pilot scene, then mark the pilot OK to make the rest.</p>
    {/if}
    {#if batching}
      <p class="muted hint" role="status">Making pictures: {progress} of {total} done</p>
    {/if}

    {#if continuity}
      <ContinuityView {bookId} items={view.illustrations} />
    {:else}
      <div class="grid">
        {#each view.illustrations as info (info.id)}
          <IllustrationCard {bookId} {info} open={info.id === openId} making={info.making || making(info.id)} onopen={(id) => (openId = id)} />
        {/each}
      </div>
    {/if}

    {#if openId}
      <ReviewDrawer
        bind:this={drawer}
        bind:openId
        {bookId}
        items={view.illustrations}
        characters={book.spec.characters}
        places={book.spec.places}
        {staleBy}
        {readOnly}
        {runs}
        {onbook}
        onview={tookView}
        onchanged={() => void load()}
        onmore={(id) => ask('ids', [id])}
        onclose={() => (openId = null)}
      />
    {/if}
  {:else if !loadError}
    <p class="muted" aria-live="polite">Loading the illustrations…</p>
  {/if}

  {#if view}
    <StepFooter status={footerStatus} primary={footer.primary} secondary={footer.secondary} />
  {/if}
</section>

{#if confirm}
  <BatchConfirm estimate={confirm.estimate} skipPilot={confirm.skipPilot} {names} {budgetKnown} onchoose={decided} />
{/if}

<style>
  .illustrations {
    display: grid;
    gap: 1.1rem;
  }
  .hint {
    margin: 0;
    font-size: 0.9rem;
  }
  p {
    margin: 0;
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(12rem, 1fr));
    gap: 0.9rem;
  }
</style>
