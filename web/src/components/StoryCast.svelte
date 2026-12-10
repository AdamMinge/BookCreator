<script lang="ts">
  import type { BookPayload, StoryDraft } from '../lib/types'

  // Who and what the finished story has: the characters, places and things of the book, each with
  // a way to its card. The ones the app found in the story are marked. Information only: no picture
  // is made from here.
  let {
    book,
    draft,
    disabled,
    describedBy = undefined,
    onfind,
  }: {
    book: BookPayload
    draft: StoryDraft
    disabled: boolean
    /** The id of the text that says why finding is not possible. */
    describedBy?: string
    onfind: () => void
  } = $props()

  const step = $derived(`#/book/${encodeURIComponent(book.spec.id)}`)
  const found = $derived(new Set([...(draft.found_characters ?? []), ...(draft.found_places ?? [])].map((c) => c.id)))
  const items = $derived([
    ...book.spec.characters.map((c) => ({ id: c.id, name: c.name, text: c.description || c.looks, kind: 'Character', href: `${step}/characters?focus=${encodeURIComponent(`character/${c.id}`)}` })),
    ...(book.spec.places ?? []).map((p) => ({ id: p.id, name: p.name, text: p.description, kind: p.kind === 'thing' ? 'Thing' : 'Place', href: `${step}/places?focus=${encodeURIComponent(`place/${p.id}`)}` })),
  ])
</script>

<section class="card cast" aria-label="Who and what is in the story">
  <header>
    <h2>Who and what is in the story</h2>
    <button type="button" class="btn small" {disabled} aria-describedby={describedBy} onclick={onfind}>Find again</button>
  </header>
  {#if draft.cast_not_found}
    <p class="banner warning">The characters and places could not be read out of this story. The story itself is fine. Use Find again, or add them yourself.</p>
  {/if}
  {#if items.length > 0}
    <ul>
      {#each items as item (item.id)}
        <li>
          <a href={item.href}>{item.name}</a>
          <span class="badge">{item.kind}</span>
          {#if found.has(item.id)}<span class="badge new">From the story</span>{/if}
          {#if item.text}<span class="muted text">{item.text}</span>{/if}
        </li>
      {/each}
    </ul>
    <p class="muted">Open one to read and change it. No pictures are made until you ask for them, after the pages are planned.</p>
  {:else if !draft.cast_not_found}
    <p class="muted">Nobody and nothing is listed yet. Find again reads the story and lists who and what matters in it.</p>
  {/if}
</section>

<style>
  .cast {
    padding: 1rem 1.25rem;
    display: grid;
    gap: 0.75rem;
  }
  header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 1rem;
  }
  p,
  ul {
    margin: 0;
  }
  ul {
    list-style: none;
    padding: 0;
    display: grid;
    gap: 0.45rem;
  }
  li {
    display: flex;
    align-items: baseline;
    gap: 0.5rem;
    min-width: 0;
  }
  li a {
    font-weight: 600;
    flex: none;
  }
  .badge {
    flex: none;
  }
  .text {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    min-width: 0;
  }
</style>
