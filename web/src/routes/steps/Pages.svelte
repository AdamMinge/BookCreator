<script lang="ts">
  import { onDestroy, tick } from 'svelte'
  import { get } from 'svelte/store'
  import FormField from '../../components/FormField.svelte'
  import PageList from '../../components/PageList.svelte'
  import RevisionHistory from '../../components/RevisionHistory.svelte'
  import SaveState from '../../components/SaveState.svelte'
  import StepFooter, { type FooterAction } from '../../components/StepFooter.svelte'
  import StepHeader from '../../components/StepHeader.svelte'
  import StoryModelMissing, { STORY_MODEL_MISSING } from '../../components/StoryModelMissing.svelte'
  import { createAction } from '../../lib/action.svelte'
  import { waitWords } from '../../lib/activity'
  import { api, ApiError } from '../../lib/api'
  import { createAutosave } from '../../lib/autosave'
  import { message } from '../../lib/errors'
  import { focusTarget } from '../../lib/focus'
  import { isLive, lastFailure, runKey, runsFor } from '../../lib/stepRuns'
  import { continueTo } from '../../lib/steps'
  import { templatesOf } from '../../lib/templates'
  import { createViewSync } from '../../lib/viewSync'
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
  // the part of the plan the live run is on: the pages a few at a time, then the covers
  const part = $derived(mine.findLast((r) => r.state === 'running' && r.progress)?.progress ?? null)
  const locked = $derived(readOnly || generating)

  let view = $state<PlanView | null>(null)
  let plan = $state<PagePlan | null>(null)
  let savedPlan = ''
  let loadError = $state<string | null>(null)
  // What the server refused in the last change, by page. The next change that works clears it.
  let refused = $state<PlanProblem[]>([])
  const act = createAction()
  // svelte-ignore state_referenced_locally
  let countText = $state(String(book.spec.content_pages))

  const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value))

  /** Take the server's whole view, the plan on screen too. */
  function adopt(next: PlanView): void {
    view = next
    plan = next.plan ? clone(next.plan) : null
    savedPlan = JSON.stringify(plan)
    planSave.reset()
  }

  // An edit not saved yet (or refused, or being saved) stays on screen: a load then takes only the
  // labels, and the answer of a save that is out is still taken.
  const editing = () => get(planSave.state) !== 'saved'
  const sync = createViewSync<PlanView>({
    fetch: () => api.get<PlanView>(`${base}/plan`),
    keep: editing,
    take: (next, how) => {
      if (how === 'load') loadError = null
      if (how === 'load' && editing()) view = next
      else adopt(next)
    },
    fail: (e) => (loadError = message(e, 'Could not load the pages.')),
  })
  const load = sync.load

  // A finished run, a new story or a new page count changes what the plan has to be.
  const key = $derived(`${runKey(mine)}|${book.state.current.story ?? ''}|${book.spec.content_pages}`)
  $effect(() => {
    key
    void load()
  })

  const problemsOf = (e: unknown): PlanProblem[] =>
    e instanceof ApiError && e.detail
      ? e.detail.map((d) => ({ page_id: d.page_id ?? null, message: d.msg }))
      : []

  const planSave = createAutosave(async () => {
    if (!plan || JSON.stringify(plan) === savedPlan) return
    const sent = JSON.stringify(plan)
    const save = sync.saving()
    try {
      const next = await api.put<PlanView>(`${base}/plan`, plan)
      if (!save.isCurrent()) return // the screen has taken a newer whole view since: this answer is old
      refused = []
      savedPlan = sent
      sync.answered() // loads that started before this answer are older than it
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
    onbook(await api.put<BookPayload>(`${base}/settings`, { content_pages: n }))
    await planSave.flush()
    await load() // an edit the server refused stays on screen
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
    refused = []
    return act.run(async () => {
      await planSave.flush() // an edit still waiting goes first
      if (get(planSave.state) === 'error') {
        throw new Error(`Your last edit could not be saved: ${get(planSave.error) ?? 'unknown problem'}`)
      }
      try {
        return await work()
      } catch (e) {
        const found = problemsOf(e)
        refused = found
        if (found.length > 0) throw new Error(`${subject} ${found.map((p) => p.message).join(' ')}`.trim())
        throw e
      }
    })
  }

  async function change(path: string, body?: unknown, subject = ''): Promise<boolean> {
    const next = await attempt(
      () =>
        sync.action(body === undefined ? api.post<PlanView>(`${base}/${path}`) : api.post<PlanView>(`${base}/${path}`, body), (r) => r),
      subject,
    )
    if (!next) return false
    onbook(next.book)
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
  const templates = $derived(templatesOf(book.spec))

  // One primary: plan the pages, then approve them, then go on to the pictures.
  const busy = $derived(locked || act.working)
  const approved = $derived(view?.approval.status === 'approved')
  // Without the engine or a story model the pages cannot be planned: the note above says why.
  const noModel = $derived(!!view?.story_model_missing && !readOnly)
  const planButton = $derived<FooterAction>({
    label: hasPlan ? 'Plan pages again' : 'Plan pages',
    onclick: generate,
    disabled: busy || !hasStory || noModel,
    describedBy: noModel ? STORY_MODEL_MISSING : undefined,
  })
  const approveButton = $derived<FooterAction>({ label: 'Approve pages', onclick: approve, disabled: busy || !hasPlan || allProblems.some((p) => !p.warning) })
  const footer = $derived.by(() => {
    if (approved) return { primary: continueTo(bookId, 'pages'), secondary: [planButton] }
    if (hasPlan) return { primary: approveButton, secondary: [planButton] }
    return { primary: planButton, secondary: [approveButton] }
  })
</script>

<section class="pages">
  <StepHeader title="Pages">
    {#snippet intro()}
      Choose how many pages the story has, then let the story be spread over them. Each page shows its text and what its picture will show, and you can change any of it. Pictures are made later, from the approved plan.
    {/snippet}
    {#snippet tools()}<SaveState state={readOnly ? 'saved' : overall} message={$planError ?? $countError} />{/snippet}
  </StepHeader>

  {#if noModel}<StoryModelMissing actions="Plan pages" writer={book.spec.generation.story_writer} />{/if}
  {#if loadError}<div class="banner error" role="alert">{loadError}</div>{/if}
  {#if act.error}<div class="banner error" role="alert">{act.error}</div>{/if}
  {#if view && view.out_of_date_pages.length > 0}
    <p class="banner warning" role="status" aria-label="Out of date text">
      The text on page {view.out_of_date_pages.map((id) => pageNumber(id)).filter((n) => n > 0).join(', ')} no longer matches the story, because the story's beats were replaced. Plan pages again to bring them in line.
    </p>
  {/if}
  {#if failure && !generating}
    <div class="banner error" role="alert">The last try did not work: {failure} Your current plan was kept.</div>
  {/if}
  {#if generating}
    <p class="banner" role="status" aria-label="Plan progress">{#if part?.waiting}{waitWords(part.waiting)}…{:else if part?.parts}Planning the pages, part {part.part} of {part.parts}…{:else}Planning the pages…{/if} They appear here when they are ready.</p>
  {/if}

  <div class="card controls">
    <form class="count" oninput={() => countSave.schedule()} onsubmit={(e) => e.preventDefault()}>
      <FormField label="Number of story pages" id="p-count" hint="Not counting the cover. A two-page spread counts as 2." error={countInvalid ? 'Enter a whole number, 1 or more.' : null}>
        {#snippet children({ id, invalid, describedby })}
          <input {id} class="input" inputmode="numeric" bind:value={countText} disabled={readOnly} aria-invalid={invalid} aria-describedby={describedby} />
        {/snippet}
      </FormField>
    </form>
    <div class="plan-note">
      {#if view && !hasStory}
        <p class="muted">There is no written story yet. <a href="#/book/{encodeURIComponent(bookId)}/story">Write the story</a> first.</p>
      {:else if hasPlan}
        <p class="muted">Planning the pages again makes a new plan. The current one stays in the history.</p>
      {/if}
      {#if book.spec.format.kind !== 'comic'}
        <p class="muted">How much text a page has and how often a page has a picture is set in <a href="#/book/{encodeURIComponent(bookId)}/settings">Book settings</a>.</p>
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
      disabled={locked || act.working}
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

  {#if view}
    <RevisionHistory revisions={view.revisions} label="Plan history" disabled={locked || act.working} onrestore={restore} />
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
  .pages {
    display: grid;
    gap: 1.25rem;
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
  .plan-note {
    flex: 1;
    min-width: 14rem;
    padding-top: 1.45rem;
  }
  .plan-note p {
    margin: 0;
  }
  .problems {
    margin: 0;
    padding-left: 2rem;
  }
  .empty {
    text-align: center;
  }
</style>
