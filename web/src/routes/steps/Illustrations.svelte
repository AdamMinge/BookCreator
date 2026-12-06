<script lang="ts">
  import { tick } from 'svelte'
  import BatchConfirm from '../../components/BatchConfirm.svelte'
  import ContinuityView from '../../components/ContinuityView.svelte'
  import IllustrationCard from '../../components/IllustrationCard.svelte'
  import IllustrationDetail from '../../components/IllustrationDetail.svelte'
  import { api, ApiError } from '../../lib/api'
  import { focusTarget } from '../../lib/focus'
  import { isLive, pictureRuns, runKey, runsFor } from '../../lib/stepRuns'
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
  let actionError = $state<string | null>(null)
  let working = $state(false)
  let openId = $state<string | null>(null)
  let continuity = $state(false)
  let confirm = $state<{ scope: BatchScope; skipPilot: boolean; estimate: BatchEstimate } | null>(null)
  let detail = $state<{ flush: () => Promise<boolean> } | undefined>()

  // An answer to a request is dropped when the screen has since taken an answer to an action (a
  // request that started before that is out of date), or when a newer load was started (the latest
  // load wins: with pictures arriving, an older load may answer after a newer one is already out,
  // and taking it would drop the newer one, which has the last picture).
  let actionEpoch = 0
  let loadSeq = 0

  function adopt(next: IllustrationsView, fromLoad = false): void {
    if (!fromLoad) actionEpoch += 1
    view = next
    if (openId && !next.illustrations.some((i) => i.id === openId)) openId = null // replanned away
  }

  async function load(): Promise<void> {
    const mine = ++loadSeq
    const started = actionEpoch
    try {
      const next = await api.get<IllustrationsView>(`${base}/illustrations`)
      if (mine !== loadSeq || started !== actionEpoch) return
      adopt(next, true)
      loadError = null
    } catch (e) {
      if (mine !== loadSeq) return // an answer to an older request is not news
      loadError = e instanceof Error ? e.message : 'Could not load the illustrations.'
    }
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

  // An issue link names a picture ("illustration/ill-2"): open it and put the focus on its card.
  let focused: string | null = null
  $effect(() => {
    if (!focus || !view || focus === focused) return
    const id = focus.startsWith('illustration/') ? focus.slice('illustration/'.length) : null
    focused = focus
    if (id && view.illustrations.some((i) => i.id === id)) {
      openId = id
      void tick().then(() => focusTarget(focus))
    }
  })

  async function attempt<T>(work: () => Promise<T>): Promise<T | undefined> {
    actionError = null
    working = true
    try {
      return await work()
    } catch (e) {
      actionError = e instanceof Error ? e.message : 'That did not work.'
      return undefined
    } finally {
      working = false
    }
  }

  /** An edit waiting in the open picture is saved before anything is made from it. */
  async function savedFirst(): Promise<boolean> {
    return detail ? await detail.flush() : true
  }

  async function ask(scope: BatchScope, ids?: string[], skipPilot = false): Promise<void> {
    if (!(await savedFirst())) return
    const estimate = await attempt(() =>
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
    actionError = null
    working = true
    try {
      if (scope === 'pilot') await api.post(`${base}/illustrations/pilot`, body)
      else if (scope === 'remaining') await api.post(`${base}/illustrations/remaining`, { ...body, skip_pilot: skipPilot })
      else await api.post(`${base}/illustrations/generate`, body)
    } catch (e) {
      if (e instanceof ApiError && e.code === 'estimate_changed') {
        // nothing was started or approved: show the new count and ask again
        working = false
        await ask(scope, scope === 'ids' ? estimate.ids : undefined, skipPilot)
        actionError = e.message
        return
      }
      actionError = e instanceof Error ? e.message : 'That did not work.'
      return
    } finally {
      working = false
    }
    await load()
  }

  async function markPilotOk(): Promise<void> {
    const next = await attempt(() => api.post<IllustrationsView>(`${base}/illustrations/pilot-ok`))
    if (!next) return
    adopt(next)
    if (next.book) onbook(next.book)
    void load() // the answer is what the server knew when it was asked: settle on what it knows now
  }

  function opened(id: string): void {
    openId = openId === id ? null : id
  }

  const scenes = $derived((view?.illustrations ?? []).filter((i) => i.kind === 'scene'))
  const pilotMade = $derived((view?.pilot.ids.length ?? 0) > 0)
  const pilotOk = $derived(view?.pilot.ok ?? false)
  const left = $derived(view?.remaining.length ?? 0)
  const locked = $derived(readOnly || working || batching)
  const openInfo = $derived(view?.illustrations.find((i) => i.id === openId) ?? null)
  const progress = $derived(batch.reduce((n, r) => n + r.done, 0))
  const total = $derived(batch.reduce((n, r) => n + r.total, 0))
</script>

<section class="illustrations">
  <header>
    <div>
      <h1>Illustrations</h1>
      <p class="muted">
        Make the pictures, look at every version and choose the one you like. Nothing is chosen for you.
        {#if view}
          {view.paid ? 'Pictures are made by OpenAI and every request is paid.' : 'Pictures are made on this computer.'}
        {/if}
      </p>
    </div>
  </header>

  {#if loadError}<div class="banner error" role="alert">{loadError}</div>{/if}
  {#if actionError}<div class="banner error" role="alert">{actionError}</div>{/if}

  {#if view}
    <div class="toolbar card">
      <div class="row">
        <button type="button" class="btn primary" disabled={locked || scenes.length === 0} onclick={() => ask('pilot')}>Generate pilot</button>
        {#if pilotMade && !pilotOk}
          <button type="button" class="btn" disabled={locked} onclick={markPilotOk}>The pilot looks right</button>
        {:else if pilotOk}
          <span class="badge done">Pilot marked OK</span>
        {/if}
        <button type="button" class="btn primary" disabled={locked || !pilotOk || left === 0} onclick={() => ask('remaining')}>Generate all</button>
        {#if !pilotOk}
          <button type="button" class="btn small quiet" disabled={locked || left === 0} onclick={() => ask('remaining', undefined, true)}>Skip the pilot…</button>
        {/if}
        <span class="grow"></span>
        <button type="button" class="btn" aria-pressed={continuity} onclick={() => (continuity = !continuity)}>Continuity view</button>
      </div>
      {#if scenes.length === 0}
        <p class="muted hint">
          No pictures to make yet. <a href="#/book/{encodeURIComponent(bookId)}/pages">Plan the pages</a> first; every page gets a picture.
        </p>
      {:else if !pilotMade}
        <p class="muted hint">
          Start with a pilot: a few pictures that show the characters in different scenes. Check that they look right before the whole book is made.
        </p>
      {:else if !pilotOk}
        <p class="muted hint">Choose the picture you like for each pilot scene, then mark the pilot OK to make the rest.</p>
      {/if}
      {#if batching}
        <p class="muted" role="status">Making pictures: {progress} of {total} done</p>
      {/if}
    </div>

    {#if openInfo}
      {#key openInfo.id}
        <IllustrationDetail
          bind:this={detail}
          {bookId}
          info={openInfo}
          characters={book.spec.characters}
          {readOnly}
          {runs}
          {onbook}
          onview={adopt}
          onchanged={() => void load()}
          onmore={(id) => ask('ids', [id])}
          onclose={() => (openId = null)}
        />
      {/key}
    {/if}

    {#if continuity}
      <ContinuityView {bookId} items={view.illustrations} />
    {:else}
      <div class="grid">
        {#each view.illustrations as info (info.id)}
          <IllustrationCard {bookId} {info} open={info.id === openId} onopen={opened} />
        {/each}
      </div>
    {/if}
  {:else if !loadError}
    <p class="muted" aria-live="polite">Loading the illustrations…</p>
  {/if}
</section>

{#if confirm}
  <BatchConfirm estimate={confirm.estimate} skipPilot={confirm.skipPilot} onchoose={decided} />
{/if}

<style>
  .illustrations {
    display: grid;
    gap: 1.1rem;
    max-width: 72rem;
  }
  h1 {
    margin: 0 0 0.25rem;
  }
  .toolbar {
    padding: 0.8rem 1rem;
    display: grid;
    gap: 0.5rem;
  }
  .row {
    display: flex;
    gap: 0.6rem;
    align-items: center;
    flex-wrap: wrap;
  }
  .grow {
    flex: 1;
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
