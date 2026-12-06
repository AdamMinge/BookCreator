<script lang="ts">
  import { onDestroy, tick } from 'svelte'
  import { get } from 'svelte/store'
  import FormField from '../../components/FormField.svelte'
  import PageList from '../../components/PageList.svelte'
  import RevisionHistory from '../../components/RevisionHistory.svelte'
  import SaveState from '../../components/SaveState.svelte'
  import { api, ApiError } from '../../lib/api'
  import { createAutosave } from '../../lib/autosave'
  import { focusTarget } from '../../lib/focus'
  import { isLive, lastFailure, runKey, runsFor } from '../../lib/stepRuns'
  import type { BookPayload, JobRun, PagePlan, PlanProblem, PlanView } from '../../lib/types'

  let {
    bookId,
    book,
    runs,
    onbook,
    focus = null,
  }: { bookId: string; book: BookPayload; runs: JobRun[]; onbook: (payload: BookPayload) => void; focus?: string | null } = $props()

  // An issue link can name a page or cover to look at ("page/page-2", "illustration/cover").
  let focused: string | null = null
  $effect(() => {
    if (!focus || !plan || focus === focused) return
    focused = focus
    void tick().then(() => focusTarget(focus))
  })

  const base = $derived(`/books/${encodeURIComponent(bookId)}`)
  const readOnly = $derived(book.read_only)
  const mine = $derived(runsFor(runs, 'plan'))
  const generating = $derived(isLive(mine))
  const failure = $derived(lastFailure(mine))
  const locked = $derived(readOnly || generating)

  let view = $state<PlanView | null>(null)
  let plan = $state<PagePlan | null>(null)
  let savedPlan = ''
  let loadError = $state<string | null>(null)
  let actionError = $state<string | null>(null)
  // What the server refused in the last change, by page. The next change that works clears it.
  let refused = $state<PlanProblem[]>([])
  let working = $state(false)
  // svelte-ignore state_referenced_locally
  let countText = $state(String(book.spec.content_pages))

  const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value))

  // `epoch` is bumped each time the screen takes a whole view from the server; the answer to a save
  // that started before that is out of date and is ignored. A load is dropped when an answer to an
  // action was taken since it started, or when a newer load was started (the latest load wins: an
  // older one answering late must not make the newer one, which has more, look stale).
  let epoch = 0
  let actionEpoch = 0
  let loadSeq = 0

  /** Take the server's view. With `keepEdits`, the plan on screen stays (it has an edit not saved). */
  function adopt(next: PlanView, keepEdits = false, fromLoad = false): void {
    if (!fromLoad) actionEpoch += 1
    view = next
    if (keepEdits) return // the edit stays, and so does the answer of a save that is out: `epoch` is kept
    epoch += 1
    plan = next.plan ? clone(next.plan) : null
    savedPlan = JSON.stringify(plan)
    planSave.reset()
  }

  async function load(keepEdits = false): Promise<void> {
    const mine = ++loadSeq
    const started = actionEpoch
    try {
      const next = await api.get<PlanView>(`${base}/plan`)
      if (mine !== loadSeq || started !== actionEpoch) return
      // decided now, when the answer comes: an edit started while the request was out stays too
      adopt(next, keepEdits || get(planSave.state) !== 'saved', true)
      loadError = null
    } catch (e) {
      if (mine !== loadSeq) return // an answer to an older request is not news
      loadError = e instanceof Error ? e.message : 'Could not load the pages.'
    }
  }

  // A finished run, a new story or a new page count changes what the plan has to be.
  const key = $derived(`${runKey(mine)}|${book.state.current.story ?? ''}|${book.spec.content_pages}`)
  $effect(() => {
    key
    void load(get(planSave.state) !== 'saved') // an edit still waiting or refused stays on screen
  })

  const problemsOf = (e: unknown): PlanProblem[] =>
    e instanceof ApiError && e.detail
      ? e.detail.map((d) => ({ page_id: d.page_id ?? null, message: d.msg }))
      : []

  const planSave = createAutosave(async () => {
    if (!plan || JSON.stringify(plan) === savedPlan) return
    const sent = JSON.stringify(plan)
    const started = epoch
    try {
      const next = await api.put<PlanView>(`${base}/plan`, plan)
      if (started !== epoch) return
      refused = []
      savedPlan = sent
      actionEpoch += 1 // loads that started before this answer are older than it
      view = { ...next, plan: view?.plan ?? next.plan } // what is on screen stays
      onbook(next.book)
    } catch (e) {
      const found = problemsOf(e)
      if (found.length === 0) throw e
      refused = found
      return false // the text stays, unsaved, with the reasons beside it
    }
  })

  const countSave = createAutosave(async () => {
    const n = Number(countText.trim())
    if (!Number.isInteger(n) || n < 1) return false
    if (n === book.spec.content_pages) return
    await planSave.flush() // a description or cast edit still waiting is saved first, not wiped
    onbook(await api.put<BookPayload>(`${base}/spec`, { ...book.spec, content_pages: n }))
    await planSave.flush()
    await load(get(planSave.state) !== 'saved') // an edit the server refused stays on screen
  })

  onDestroy(() => {
    void planSave.flush()
    void countSave.flush()
    planSave.destroy()
    countSave.destroy()
  })

  const planState = planSave.state
  const countState = countSave.state
  const planError = planSave.error
  const countError = countSave.error
  const overall = $derived(
    [$planState, $countState].find((s) => s === 'error') ??
      [$planState, $countState].find((s) => s === 'saving') ??
      [$planState, $countState].find((s) => s === 'unsaved') ??
      'saved',
  )
  const countInvalid = $derived(!Number.isInteger(Number(countText.trim())) || Number(countText.trim()) < 1)

  async function attempt<T>(work: () => Promise<T>, subject = ''): Promise<T | undefined> {
    actionError = null
    refused = []
    working = true
    try {
      await planSave.flush() // an edit still waiting goes first
      if (get(planSave.state) === 'error') {
        actionError = `Your last edit could not be saved: ${get(planSave.error) ?? 'unknown problem'}`
        return undefined
      }
      return await work()
    } catch (e) {
      const found = problemsOf(e)
      refused = found
      actionError =
        found.length > 0 ? `${subject} ${found.map((p) => p.message).join(' ')}`.trim() : e instanceof Error ? e.message : 'That did not work.'
      return undefined
    } finally {
      working = false
    }
  }

  async function change(path: string, body?: unknown, subject = ''): Promise<boolean> {
    const next = await attempt(
      () => (body === undefined ? api.post<PlanView>(`${base}/${path}`) : api.post<PlanView>(`${base}/${path}`, body)),
      subject,
    )
    if (!next) return false
    adopt(next)
    onbook(next.book)
    void load(get(planSave.state) !== 'saved') // settle on what the server knows now (it cannot loop: a load never starts an action)
    return true
  }

  async function move(pageId: string, to: number): Promise<void> {
    if (!plan) return
    const before = plan.pages
    const from = before.findIndex((p) => p.id === pageId)
    if (from < 0) return
    const pages = [...before]
    pages.splice(to, 0, ...pages.splice(from, 1))
    plan.pages = pages // shown at once; put back if the server refuses
    if (!(await change('plan/pages/move', { page_id: pageId, to_index: to }, `Page ${from + 1} could not be moved.`)) && plan) {
      plan.pages = before
    }
  }

  const retemplate = (pageId: string, template: string) =>
    change(`plan/pages/${encodeURIComponent(pageId)}/template`, { template }, `Page ${pageNumber(pageId)} could not change its template.`)
  const split = (pageId: string) =>
    change(`plan/pages/${encodeURIComponent(pageId)}/split`, {}, `Page ${pageNumber(pageId)} could not be split.`)
  const merge = (pageId: string, withId: string) =>
    change('plan/pages/merge', { page_id: pageId, with_page_id: withId }, `Pages ${pageNumber(pageId)} and ${pageNumber(withId)} could not be merged.`)
  const generate = async () => {
    await attempt(() => api.post(`${base}/plan/generate`))
  }
  const approve = () => change('plan/approve', undefined, 'The plan cannot be approved yet.')
  const restore = (rev: string) => change('plan/restore', { rev })

  const pageNumber = (pageId: string) => (plan?.pages.findIndex((p) => p.id === pageId) ?? -1) + 1

  const allProblems = $derived([
    ...(view?.problems ?? []),
    ...refused.filter((r) => !(view?.problems ?? []).some((p) => p.page_id === r.page_id && p.message === r.message)),
  ])
  const general = $derived(allProblems.filter((p) => p.page_id === null))
  const hasPlan = $derived(plan !== null)
  const hasStory = $derived((view?.story_beats ?? 0) > 0)
  const templates = $derived(book.spec.format.templates ?? [])
</script>

<section class="pages">
  <header>
    <div>
      <h1>Pages</h1>
      <p class="muted">Choose how many pages the story has, then let the story be spread over them. Every page gets a picture, and you can change any of it.</p>
    </div>
    <SaveState state={readOnly ? 'saved' : overall} message={$planError ?? $countError} />
  </header>

  {#if loadError}<div class="banner error" role="alert">{loadError}</div>{/if}
  {#if actionError}<div class="banner error" role="alert">{actionError}</div>{/if}
  {#if view && view.out_of_date_pages.length > 0}
    <p class="banner warning" role="status" aria-label="Out of date text">
      The text on page {view.out_of_date_pages.map((id) => pageNumber(id)).filter((n) => n > 0).join(', ')} no longer matches the story, because the story's beats were replaced. Plan pages again to bring them in line.
    </p>
  {/if}
  {#if failure && !generating}
    <div class="banner error" role="alert">The last try did not work: {failure} Your current plan was kept.</div>
  {/if}
  {#if generating}
    <p class="banner" role="status" aria-label="Plan progress">Planning the pages… They appear here when they are ready.</p>
  {/if}

  <div class="card controls">
    <form class="count" oninput={() => countSave.schedule()} onsubmit={(e) => e.preventDefault()}>
      <FormField label="Number of story pages" id="p-count" hint="Not counting the cover. A two-page spread counts as 2." error={countInvalid ? 'Enter a whole number, 1 or more.' : null}>
        {#snippet children({ id, invalid, describedby })}
          <input {id} class="input" inputmode="numeric" bind:value={countText} disabled={readOnly} aria-invalid={invalid} aria-describedby={describedby} />
        {/snippet}
      </FormField>
    </form>
    <div class="plan-button">
      <button type="button" class="btn primary" disabled={locked || working || !hasStory} onclick={generate}>
        {hasPlan ? 'Plan pages again' : 'Plan pages'}
      </button>
      {#if view && !hasStory}
        <p class="muted">There is no written story yet. <a href="#/book/{encodeURIComponent(bookId)}/story">Write the story</a> first.</p>
      {:else if hasPlan}
        <p class="muted">Planning again makes a new plan. The current one stays in the history.</p>
      {/if}
    </div>
  </div>

  {#if general.length > 0}
    <ul class="problems banner warning" aria-label="Problems with the plan">
      {#each general as problem, i (i)}<li>{problem.message}</li>{/each}
    </ul>
  {/if}

  {#if plan}
    <PageList
      bind:plan
      problems={allProblems}
      characters={book.spec.characters}
      {templates}
      disabled={locked || working}
      onedit={() => planSave.schedule()}
      onmove={move}
      ontemplate={retemplate}
      onsplit={split}
      onmerge={merge}
      backCover={book.spec.format.front_matter?.back_cover === true}
    />
  {:else if view}
    <p class="muted empty">No pages yet. Plan them from the story above.</p>
  {/if}

  <section class="card approval" aria-label="Approval">
    <div>
      <h2>Approval</h2>
      <p class="muted">Approving marks this plan as the one to make pictures from. It never stops you from changing anything.</p>
    </div>
    {#if view}
      <span class="badge" class:done={view.approval.status === 'approved'} class:attention={view.approval.status === 'changes_not_approved'}>
        {view.approval.label}
      </span>
    {/if}
    <button
      type="button"
      class="btn primary"
      disabled={locked || working || !hasPlan || allProblems.length > 0 || view?.approval.status === 'approved'}
      onclick={approve}
    >
      Approve pages
    </button>
  </section>

  {#if view}
    <RevisionHistory revisions={view.revisions} label="Plan history" disabled={locked || working} onrestore={restore} />
  {/if}
</section>

<style>
  .pages {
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
  }
  .controls {
    display: flex;
    flex-wrap: wrap;
    gap: 1rem 2rem;
    align-items: flex-start;
  }
  .count {
    width: 16rem;
  }
  .plan-button {
    display: grid;
    gap: 0.4rem;
    align-content: start;
    padding-top: 1.45rem;
  }
  .problems {
    margin: 0;
    padding-left: 2rem;
  }
  .empty {
    text-align: center;
  }
  .approval {
    display: grid;
    grid-template-columns: 1fr auto auto;
    gap: 0.75rem;
    align-items: center;
  }
</style>
