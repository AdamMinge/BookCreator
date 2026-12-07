<script lang="ts">
  import { createAction } from '../lib/action.svelte'
  import { api } from '../lib/api'
  import { message } from '../lib/errors'
  import { runKey } from '../lib/stepRuns'
  import { lookStatus } from '../lib/subjects'
  import type { BookPayload, CandidateList, JobRun, ViewRole } from '../lib/types'
  import { createViewSync } from '../lib/viewSync'
  import CandidateGrid from './CandidateGrid.svelte'

  // A character's views (face, full body, three-quarter), each made from the chosen design. The
  // design panel's approval waits until every view is chosen and was made from that design.
  let {
    book,
    characterId,
    design,
    disabled,
    making,
    lead = false,
    runs,
    onbook,
    flush,
    ready = $bindable(false),
    why = $bindable(null),
  }: {
    book: BookPayload
    characterId: string
    /** The chosen design: every view is made from it. */
    design: string | null
    disabled: boolean
    /** Pictures of this character are being made. */
    making: boolean
    /** This card has the screen's one primary action. */
    lead?: boolean
    runs: JobRun[]
    onbook: (payload: BookPayload) => void
    flush: () => Promise<void>
    /** Every view is chosen and made from the chosen design. */
    ready?: boolean
    /** Why the views are not ready, in words. */
    why?: string | null
  } = $props()

  const VIEWS: { role: ViewRole; label: string }[] = [
    { role: 'face', label: 'Face' },
    { role: 'body', label: 'Full body' },
    { role: 'three_quarter', label: 'Three-quarter' },
  ]
  const empty = (target: string): CandidateList => ({ target, selected: null, candidates: [] })

  // svelte-ignore state_referenced_locally
  let views = $state<Record<ViewRole, CandidateList>>({
    face: empty(`view/${characterId}/face`),
    body: empty(`view/${characterId}/body`),
    three_quarter: empty(`view/${characterId}/three_quarter`),
  })
  let notice = $state<string | null>(null)
  let undoTarget = $state<string | null>(null)
  const act = createAction()

  const bookId = $derived(book.spec.id)
  const base = $derived(`/books/${encodeURIComponent(bookId)}`)
  const mine = $derived(`${base}/characters/${encodeURIComponent(characterId)}`)
  const status = $derived(lookStatus(book, characterId))
  const off = $derived(disabled || act.working)
  const progress = $derived(runKey(runs))

  // A view made from another design than the chosen one cannot be approved with it.
  const mismatched = $derived(
    Object.fromEntries(
      VIEWS.flatMap(({ role }) => {
        const chosen = views[role].candidates.find((c) => c.id === views[role].selected)
        return chosen && design && chosen.from_design !== design ? [[role, chosen.id]] : []
      }),
    ) as Partial<Record<ViewRole, string>>,
  )
  const complete = $derived(design !== null && VIEWS.every(({ role }) => views[role].selected !== null))
  $effect(() => {
    const wrong = Object.keys(mismatched).length > 0
    ready = complete && !wrong
    why = !complete
      ? 'Choose a design and a picture for each of the three views to approve them.'
      : wrong
        ? 'Some views were made from a different design. Make them again from the chosen design.'
        : null
  })

  const fetchList = (target: string) => api.get<CandidateList>(`${base}/candidates?target=${encodeURIComponent(target)}`)

  // The latest refresh wins, and the answer to a choice wins over a refresh that started before it.
  const pictures = createViewSync<Record<ViewRole, CandidateList>>({
    fetch: async () => {
      const [face, body, three] = await Promise.all(VIEWS.map(({ role }) => fetchList(`view/${characterId}/${role}`)))
      return { face, body, three_quarter: three }
    },
    take: (next) => (views = next),
    fail: (e) => (act.error = message(e, 'Could not load the pictures.')),
  })

  $effect(() => {
    progress
    characterId
    void pictures.load()
  })

  const choose = (role: ViewRole, id: string, label: string) =>
    act.run(async () => {
      const target = views[role].target
      const payload = await pictures.action(api.post<BookPayload>(`${base}/select`, { target, candidate_id: id }), () => ({
        ...views,
        [role]: { ...views[role], selected: id },
      }))
      onbook(payload)
      notice = `Chose the ${label.toLowerCase()} view.`
      undoTarget = target
    })

  const undo = (target: string) =>
    act.run(async () => {
      onbook(await api.post<BookPayload>(`${base}/undo-selection`, { target }))
      pictures.answered()
      notice = 'Choice undone.'
      undoTarget = null
      await pictures.load()
    })

  const makeViews = (roles?: ViewRole[]) =>
    act.run(async () => {
      await flush()
      onbook(await api.post<BookPayload>(`${mine}/views`, { canonical_candidate_id: design, ...(roles ? { roles } : {}) }))
      notice = 'Making views from the chosen design.'
      undoTarget = null
    })

  const noViews = $derived(VIEWS.every(({ role }) => views[role].candidates.length === 0))
</script>

<div class="block">
  {#if act.error}<div class="banner error" role="alert">{act.error}</div>{/if}
  <div class="row">
    <h4>2. Views</h4>
    <button
      type="button"
      class="btn small"
      class:primary={lead && design !== null && noViews}
      disabled={off || making || design === null}
      onclick={() => makeViews()}
    >
      Generate views from the chosen design
    </button>
  </div>
  {#if design === null}<p class="muted">Choose a design first. Every view is made from it.</p>{/if}
  <div class="slots">
    {#each VIEWS as { role, label } (role)}
      <div class="slot">
        <div class="row">
          <h5>{label}</h5>
          <button
            type="button"
            class="btn small quiet"
            aria-label="Make another {label.toLowerCase()} view"
            disabled={off || making || design === null}
            onclick={() => makeViews([role])}
          >
            Make another
          </button>
        </div>
        <CandidateGrid
          {bookId}
          candidates={views[role].candidates}
          selectedId={views[role].selected}
          label="{label.toLowerCase()} view"
          size={140}
          disabled={off}
          staleBadges={status !== 'stale'}
          notices={mismatched[role] ? { [mismatched[role]]: 'Made from a different design' } : {}}
          onselect={(id) => choose(role, id, label)}
        />
      </div>
    {/each}
  </div>
  {#if notice}
    <p class="toast" role="status">
      {notice}
      {#if undoTarget}<button type="button" class="btn small quiet" disabled={off} onclick={() => undoTarget && undo(undoTarget)}>Undo</button>{/if}
    </p>
  {/if}
</div>

<style>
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
  h4,
  h5 {
    margin: 0;
  }
  p {
    margin: 0;
  }
  .slots {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr));
    gap: 1rem;
  }
  .slot {
    display: grid;
    gap: 0.4rem;
    align-content: start;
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
