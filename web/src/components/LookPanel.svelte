<script lang="ts">
  import { createAction } from '../lib/action.svelte'
  import { api } from '../lib/api'
  import { message } from '../lib/errors'
  import { isLive, runKey, runsFor } from '../lib/stepRuns'
  import type { BookPayload, CandidateList, Character, ItemStatus, JobRun, ViewRole } from '../lib/types'
  import { createViewSync } from '../lib/viewSync'
  import CandidateGrid from './CandidateGrid.svelte'

  let {
    bookId,
    character,
    status,
    readOnly,
    runs,
    onbook,
    flush,
  }: {
    bookId: string
    character: Character
    status: ItemStatus | undefined
    readOnly: boolean
    runs: JobRun[]
    onbook: (payload: BookPayload) => void
    /** Wait for the card's saves (the description, outfits, photos) to land; throws if the last
    one failed. Anything made or approved from the card waits for it. */
    flush: () => Promise<void>
  } = $props()

  const VIEWS: { role: ViewRole; label: string }[] = [
    { role: 'face', label: 'Face' },
    { role: 'body', label: 'Full body' },
    { role: 'three_quarter', label: 'Three-quarter' },
  ]
  const empty = (target: string): CandidateList => ({ target, selected: null, candidates: [] })

  // svelte-ignore state_referenced_locally
  let designs = $state<CandidateList>(empty(`design/${character.id}`))
  // svelte-ignore state_referenced_locally
  let views = $state<Record<ViewRole, CandidateList>>({
    face: empty(`view/${character.id}/face`),
    body: empty(`view/${character.id}/body`),
    three_quarter: empty(`view/${character.id}/three_quarter`),
  })
  let notice = $state<string | null>(null)
  // What the Undo button undoes: the last choice made in this card, named by its target.
  let undoTarget = $state<string | null>(null)
  const act = createAction()

  const base = $derived(`/books/${encodeURIComponent(bookId)}`)
  // The runs of this character, found by their target (never by their label: two characters can
  // share a name, and a label is for people).
  const making = $derived(isLive(runsFor(runs, `character:${character.id}`)))
  // Pictures change when a run of this book moves on, so the lists are fetched again then.
  const progress = $derived(runKey(runs))

  const complete = $derived(
    designs.selected !== null && VIEWS.every(({ role }) => views[role].selected !== null),
  )
  // A view made from another design than the chosen one cannot be approved with it.
  const mismatched = $derived(
    Object.fromEntries(
      VIEWS.flatMap(({ role }) => {
        const chosen = views[role].candidates.find((c) => c.id === views[role].selected)
        return chosen && designs.selected && chosen.from_design !== designs.selected ? [[role, chosen.id]] : []
      }),
    ) as Partial<Record<ViewRole, string>>,
  )
  const canApprove = $derived(complete && Object.keys(mismatched).length === 0 && !readOnly && !act.working)

  interface Pictures {
    designs: CandidateList
    views: Record<ViewRole, CandidateList>
  }

  async function fetchList(target: string): Promise<CandidateList> {
    return api.get<CandidateList>(`${base}/candidates?target=${encodeURIComponent(target)}`)
  }

  // The latest refresh wins: with pictures arriving, an older one may answer after a newer one; and
  // the answer to a choice wins over a refresh that started before it.
  const pictures = createViewSync<Pictures>({
    fetch: async () => {
      const [d, face, body, three] = await Promise.all([
        fetchList(`design/${character.id}`),
        ...VIEWS.map(({ role }) => fetchList(`view/${character.id}/${role}`)),
      ])
      return { designs: d, views: { face, body, three_quarter: three } }
    },
    take: (next) => {
      designs = next.designs
      views = next.views
    },
    fail: (e) => (act.error = message(e, 'Could not load the pictures.')),
  })

  $effect(() => {
    progress
    character.id
    void pictures.load()
  })

  /** The lists as they are, with `id` chosen in the list of `target`. */
  function chosen(target: string, id: string): Pictures {
    const pick = (list: CandidateList) => (list.target === target ? { ...list, selected: id } : list)
    return {
      designs: pick(designs),
      views: { face: pick(views.face), body: pick(views.body), three_quarter: pick(views.three_quarter) },
    }
  }

  const choose = (list: CandidateList, id: string, what: string) =>
    act.run(async () => {
      const target = list.target
      const payload = await pictures.action(
        api.post<BookPayload>(`${base}/select`, { target, candidate_id: id }),
        () => chosen(target, id),
      )
      onbook(payload)
      notice = `Chose ${what}.`
      undoTarget = target
    })

  const undo = (target: string) =>
    act.run(async () => {
      onbook(await api.post<BookPayload>(`${base}/undo-selection`, { target }))
      pictures.answered() // a refresh that started before the undo is out of date
      notice = 'Choice undone.'
      undoTarget = null
      await pictures.load()
    })

  const mine = $derived(`${base}/characters/${encodeURIComponent(character.id)}`)

  // Designs, views and approval are made from what the card has saved: an edit on its way (the
  // description saved when its box lost the focus to this button) lands first.
  const makeDesigns = () =>
    act.run(async () => {
      await flush()
      await api.post(`${mine}/designs`, {})
      notice = 'Making designs. They appear here as they are done.'
      undoTarget = null
    })

  const makeViews = (roles?: ViewRole[]) =>
    act.run(async () => {
      await flush()
      const payload = await api.post<BookPayload>(`${mine}/views`, {
        canonical_candidate_id: designs.selected,
        ...(roles ? { roles } : {}),
      })
      onbook(payload)
      notice = 'Making views from the chosen design.'
      undoTarget = null
    })

  const approve = () =>
    act.run(async () => {
      await flush()
      onbook(await api.post<BookPayload>(`${mine}/approve`))
      notice = `${character.name}'s references are approved.`
      undoTarget = null
    })

  // "Accept as is" for the references: the look approved before stays, as things are now.
  const keepOldLook = () =>
    act.run(async () => {
      await flush()
      onbook(await api.post<BookPayload>(`${base}/accept-stale`, { target: `references/${character.id}` }))
      pictures.answered()
      notice = `${character.name}'s old look is kept as it is.`
      undoTarget = null
      void pictures.load()
    })

  const disabled = $derived(readOnly || act.working)
</script>

<section class="look" aria-label="How {character.name} looks">
  {#if act.error}<div class="banner error" role="alert">{act.error}</div>{/if}

  <div class="block">
    <div class="row">
      <h4>1. Design</h4>
      <button type="button" class="btn small primary" disabled={disabled || making} onclick={makeDesigns}>Generate designs</button>
      {#if making}<span class="muted" role="status">Making pictures…</span>{/if}
    </div>
    <CandidateGrid
      {bookId}
      candidates={designs.candidates}
      selectedId={designs.selected}
      label="design"
      {disabled}
      onselect={(id) => choose(designs, id, `design ${designs.candidates.findIndex((c) => c.id === id) + 1}`)}
    />
  </div>

  <div class="block">
    <div class="row">
      <h4>2. Views</h4>
      <button type="button" class="btn small primary" disabled={disabled || making || designs.selected === null} onclick={() => makeViews()}>
        Generate views from the chosen design
      </button>
    </div>
    {#if designs.selected === null}<p class="muted">Choose a design first. Every view is made from it.</p>{/if}
    <div class="slots">
      {#each VIEWS as { role, label } (role)}
        <div class="slot">
          <div class="row">
            <h5>{label}</h5>
            <button type="button" class="btn small quiet" aria-label="Make another {label.toLowerCase()} view" disabled={disabled || making || designs.selected === null} onclick={() => makeViews([role])}>
              Make another
            </button>
          </div>
          <CandidateGrid
            {bookId}
            candidates={views[role].candidates}
            selectedId={views[role].selected}
            label="{label.toLowerCase()} view"
            size={140}
            {disabled}
            notices={mismatched[role] ? { [mismatched[role]]: 'Made from a different design' } : {}}
            onselect={(id) => choose(views[role], id, `the ${label.toLowerCase()} view`)}
          />
        </div>
      {/each}
    </div>
  </div>

  <div class="block">
    <div class="row">
      <h4>3. Approve</h4>
      <button type="button" class="btn small primary" disabled={!canApprove} onclick={approve}>
        {status === 'fresh' || status === 'accepted' ? 'Approve again' : 'Approve references'}
      </button>
      {#if status === 'stale'}
        <button type="button" class="btn small" {disabled} onclick={keepOldLook}>Keep the old look</button>
      {/if}
    </div>
    {#if status === 'stale'}
      <p class="muted">Keeping the old look accepts the references approved before as they are, as things are now. Approving new pictures replaces them.</p>
    {/if}
    {#if !complete}
      <p class="muted">Choose a design and a picture for each of the three views to approve them.</p>
    {:else if Object.keys(mismatched).length > 0}
      <p class="muted">Some views were made from a different design. Make them again from the chosen design.</p>
    {/if}
  </div>

  {#if notice}
    <p class="toast" role="status">
      {notice}
      {#if undoTarget}<button type="button" class="btn small quiet" {disabled} onclick={() => undoTarget && undo(undoTarget)}>Undo</button>{/if}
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
  h4,
  h5 {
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
