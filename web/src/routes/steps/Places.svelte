<script lang="ts">
  import PlaceCard from '../../components/PlaceCard.svelte'
  import StepFooter from '../../components/StepFooter.svelte'
  import StepHeader from '../../components/StepHeader.svelte'
  import { tick } from 'svelte'
  import { createAction } from '../../lib/action.svelte'
  import { api } from '../../lib/api'
  import { focusTarget } from '../../lib/focus'
  import { continueTo } from '../../lib/steps'
  import { isApproved, makeMissingLooks } from '../../lib/subjects'
  import type { BookPayload, JobRun, PlaceKind } from '../../lib/types'

  let {
    bookId,
    book,
    runs,
    onbook,
    focus = null,
  }: {
    bookId: string
    book: BookPayload
    runs: JobRun[]
    onbook: (payload: BookPayload) => void
    /** A link asked for a card ("place/garden", "character/max"): it takes the focus. */
    focus?: string | null
  } = $props()

  let focused: string | null = null
  $effect(() => {
    if (!focus) focused = null // the address let go of it: a link may ask for it again
    if (!focus || focus === focused) return
    focused = focus
    void tick().then(() => focusTarget(focus))
  })

  const NAME_MAX = 80

  let newName = $state('')
  let newKind = $state<PlaceKind>('place')
  const act = createAction()

  const readOnly = $derived(book.read_only)
  const base = $derived(`/books/${encodeURIComponent(bookId)}`)

  async function add(): Promise<void> {
    const name = newName.trim()
    if (!name) return
    const payload = await act.run(() => api.post<BookPayload>(`${base}/places`, { name, kind: newKind }))
    if (payload) {
      newName = ''
      onbook(payload)
    }
  }

  // One primary on the screen: the next step of the first item that needs the author; once every
  // one is approved (or there are none: the step is optional), going on to the pictures.
  const places = $derived(book.spec.places)
  const approvedCount = $derived(places.filter((p) => isApproved(book.statuses.references[p.id])).length)
  const lead = $derived(places.find((p) => !isApproved(book.statuses.references[p.id]))?.id ?? null)
  const without = $derived(places.filter((p) => book.statuses.references[p.id] === 'missing').length)
  let notice = $state<string | null>(null)
  const makeAll = async () => {
    notice = null
    const started = await act.run(() => makeMissingLooks(book, 'place', runs))
    if (started !== undefined)
      notice = started > 0 ? `Making looks for ${started}. Choose from them as they are done.` : 'Every one has looks to choose from already, or they are being made.'
  }
  const stale = $derived(places.filter((p) => book.statuses.references[p.id] === 'stale').length)
  const footerStatus = $derived(
    places.length === 0
      ? 'Optional. No places or things yet.'
      : `${approvedCount} of ${places.length} approved` + (stale > 0 ? ` · ${stale} out of date` : ''),
  )
</script>

<section class="places">
  <StepHeader title="Places & things">
    {#snippet intro()}
      Places and things that should look the same on every page. The ones that matter in the story are listed for you, and you can add your own, such as your garden or a favourite toy. A photo helps; a description is enough.
    {/snippet}
  </StepHeader>

  <div class="add card">
    <label for="new-place">New place or thing</label>
    <input
      id="new-place"
      class="input"
      bind:value={newName}
      maxlength={NAME_MAX}
      disabled={readOnly}
      placeholder={newKind === 'thing' ? 'Teddy' : "Grandma's garden"}
      onkeydown={(e) => e.key === 'Enter' && add()}
    />
    <fieldset class="kinds">
      <legend class="visually-hidden">Kind</legend>
      <label class="radio"><input type="radio" name="new-kind" value="place" bind:group={newKind} disabled={readOnly} /> Place</label>
      <label class="radio"><input type="radio" name="new-kind" value="thing" bind:group={newKind} disabled={readOnly} /> Thing</label>
    </fieldset>
    <button type="button" class="btn" disabled={readOnly || act.working || !newName.trim()} onclick={add}>Add</button>
  </div>

  {#if act.error}<div class="banner error" role="alert">{act.error}</div>{/if}
  {#if notice}<div class="banner" role="status">{notice}</div>{/if}

  {#each places as place (place.id)}
    <PlaceCard {book} {place} {runs} {onbook} lead={place.id === lead} />
  {:else}
    <p class="muted empty">Nothing here yet. You can skip this step, or add the first one above.</p>
  {/each}

  <!-- The step is optional and never blocks: going on is always there, as the one primary once every
       item is approved, and otherwise as a secondary, while the lead card holds the primary. -->
  <StepFooter
    status={footerStatus}
    primary={lead === null ? continueTo(bookId, 'places') : undefined}
    secondary={[
      ...(without > 1 ? [{ label: 'Make all looks', onclick: makeAll, disabled: readOnly || act.working }] : []),
      ...(lead === null ? [] : [continueTo(bookId, 'places')]),
    ]}
  />
</section>

<style>
  .places {
    display: grid;
    gap: 1.25rem;
  }
  .add {
    display: flex;
    gap: 0.75rem;
    align-items: center;
    padding: 0.8rem 1rem;
    flex-wrap: wrap;
  }
  .add .input {
    flex: 1;
    min-width: 10rem;
    width: auto;
  }
  .kinds {
    border: 0;
    margin: 0;
    padding: 0;
    display: flex;
    gap: 0.9rem;
  }
  label {
    font-weight: 600;
  }
  .radio {
    display: inline-flex;
    gap: 0.35rem;
    align-items: center;
    font-weight: 550;
  }
  .empty {
    text-align: center;
  }
</style>
