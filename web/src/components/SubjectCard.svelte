<script lang="ts">
  import type { Snippet } from 'svelte'
  import type { SaveState as SaveStateName } from '../lib/autosave'
  import { fileUrl } from '../lib/files'
  import { isApproved } from '../lib/subjects'
  import type { ItemStatus } from '../lib/types'
  import ConfirmDialog from './ConfirmDialog.svelte'
  import PhotoInput from './PhotoInput.svelte'
  import SaveState from './SaveState.svelte'

  // The card of one subject (a character, a place or a thing): its name and kind, where its
  // look stands, its photos with the consent to use them, and Remove. Approved, it folds to one row
  // (name, the approved look, "in 4 pictures", Edit); otherwise it is open. What it is described by
  // (`fields`) and how its look is made (`extra`) come from the kind of subject.
  let {
    bookId,
    name,
    focusKey = undefined,
    kindLabel,
    status,
    reason = null,
    readOnly,
    saveState,
    saveError = null,
    look = [],
    usedIn = [],
    photos,
    useWithOpenai,
    imageProvider,
    photoOf = 'character',
    onaddphotos,
    onremovephoto,
    ontogglephotos,
    canExport = false,
    onexport,
    onremove,
    note = null,
    problem = null,
    problemAction = null,
    fields,
    extra,
  }: {
    bookId: string
    name: string
    /** What a link to this card names ("place/garden"): the card can be focused by it. */
    focusKey?: string
    /** What kind of subject it is, for its badge ("Character", "Place"). */
    kindLabel: string
    status: ItemStatus | undefined
    /** Why the approved look is out of date, in words. */
    reason?: string | null
    readOnly: boolean
    saveState: SaveStateName
    saveError?: string | null
    /** The approved look: its pictures, each with what it shows ("face"). */
    look?: { path: string; label: string }[]
    /** The pictures the subject is in. */
    usedIn?: string[]
    photos: string[]
    useWithOpenai: boolean
    imageProvider: 'openai' | 'local'
    /** What its photos show ("character", "place", "thing"), for what the photo switch says. */
    photoOf?: string
    onaddphotos: (files: File[]) => void
    onremovephoto: (path: string) => void
    ontogglephotos: (value: boolean) => void
    canExport?: boolean
    onexport?: () => void
    /** Remove it from the book, once the author confirmed. */
    onremove: () => void
    /** A short note from the last thing done here ("Saved to …"). */
    note?: string | null
    /** Why something the author asked for here could not be done, and what to do (it cannot be removed yet). */
    problem?: string | null
    /** A button that goes with the problem ("Remove it from the story too"). */
    problemAction?: { label: string; onclick: () => void } | null
    fields: Snippet
    extra: Snippet
  } = $props()

  // svelte-ignore state_referenced_locally
  let open = $state(!isApproved(status))
  let confirmRemove = $state(false)
  // Approving folds the card; a look that needs the author again opens it.
  // svelte-ignore state_referenced_locally
  let before = status
  $effect(() => {
    const now = status
    if (now === before) return
    if (isApproved(now) && !isApproved(before)) open = false
    else if (!isApproved(now)) open = true
    before = now
  })

  const badge = $derived(
    isApproved(status)
      ? { text: 'Approved', kind: 'done' }
      : status === 'stale'
        ? { text: 'Out of date', kind: 'stale' }
        : { text: 'Not approved', kind: '' },
  )
  const inPictures = $derived(usedIn.length === 0 ? null : `in ${usedIn.length} ${usedIn.length === 1 ? 'picture' : 'pictures'}`)
</script>

<article class="card subject" class:folded={!open} aria-label={name} data-focus={focusKey} tabindex="-1">
  <header>
    <h3>{name}</h3>
    <span class="badge kind">{kindLabel}</span>
    <span class="badge {badge.kind}">{badge.text}</span>
    {#if !open}
      {#if look.length > 0}
        <ul class="look" aria-label="The approved look">
          {#each look as picture (picture.path)}
            <li><img src={fileUrl(bookId, picture.path, 128)} alt="{name}, {picture.label}" loading="lazy" /></li>
          {/each}
        </ul>
      {/if}
      {#if inPictures}<span class="muted uses">{inPictures}</span>{/if}
    {/if}
    <span class="grow"></span>
    {#if open}<SaveState state={saveState} message={saveError} />{/if}
    {#if isApproved(status) || !open}
      <button type="button" class="btn small" aria-expanded={open} onclick={() => (open = !open)}>{open ? 'Fold' : 'Edit'}</button>
    {/if}
  </header>

  {#if open}
    {#if status === 'stale' && reason}
      <p class="banner warning reason" role="status">{reason} Make the pictures again and approve them, or keep the old look.</p>
    {/if}

    {@render fields()}

    <div class="photos">
      <h4>Photos</h4>
      <PhotoInput
        {bookId}
        {photos}
        {useWithOpenai}
        {imageProvider}
        what={photoOf}
        disabled={readOnly}
        onadd={onaddphotos}
        onremove={onremovephoto}
        ontoggle={ontogglephotos}
      />
    </div>

    {@render extra()}

    {#if problem}
      <div class="banner warning problem" role="alert">
        <p>{problem}</p>
        {#if problemAction}
          <button type="button" class="btn small" disabled={readOnly} onclick={problemAction.onclick}>{problemAction.label}</button>
        {/if}
      </div>
    {/if}

    <footer>
      {#if onexport}<button type="button" class="btn small" disabled={!canExport} onclick={onexport}>Export…</button>{/if}
      <button type="button" class="btn small danger" disabled={readOnly} onclick={() => (confirmRemove = true)}>Remove…</button>
      {#if note}<span class="muted" role="status">{note}</span>{/if}
    </footer>
  {/if}
</article>

{#if confirmRemove}
  <ConfirmDialog
    title="Remove {name}?"
    message="{name} leaves this book. The pictures stay in the book's folder."
    dismissId="keep"
    onchoose={(choice) => {
      confirmRemove = false
      if (choice === 'remove') onremove()
    }}
    choices={[
      { id: 'keep', label: 'Keep' },
      { id: 'remove', label: 'Remove', kind: 'danger' },
    ]}
  />
{/if}

<style>
  .subject {
    padding: 1.1rem 1.25rem 1.25rem;
    display: grid;
    gap: 1rem;
  }
  .subject:focus-visible {
    outline: 2px solid var(--focus);
    outline-offset: 2px;
  }
  .subject.folded {
    padding: 0.7rem 1.25rem;
  }
  header {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    flex-wrap: wrap;
  }
  h3,
  h4 {
    margin: 0;
  }
  .grow {
    flex: 1;
  }
  .look {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    gap: 0.35rem;
  }
  .look img {
    width: 2.75rem;
    height: 2.75rem;
    object-fit: cover;
    border-radius: 6px;
    border: 1px solid var(--line);
    display: block;
  }
  .uses {
    font-size: 0.9rem;
  }
  .reason,
  .problem {
    margin: 0;
  }
  .problem {
    display: grid;
    gap: 0.5rem;
    justify-items: start;
  }
  .problem p {
    margin: 0;
  }
  .photos {
    display: grid;
    gap: 0.5rem;
  }
  footer {
    display: flex;
    gap: 0.6rem;
    align-items: center;
    flex-wrap: wrap;
  }
</style>
