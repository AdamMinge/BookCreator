<script lang="ts">
  import { fileUrl } from '../lib/files'

  let {
    bookId,
    photos,
    what = 'character',
    disabled = false,
    onadd,
    onremove,
  }: {
    bookId: string
    photos: string[]
    /** What the photos show: "character", "place" or "thing". */
    what?: string
    disabled?: boolean
    onadd: (files: File[]) => void
    onremove: (path: string) => void
  } = $props()

  let input: HTMLInputElement
  const uid = Math.random().toString(36).slice(2, 8)

  function picked(): void {
    const files = Array.from(input.files ?? [])
    input.value = '' // the same file can be picked again later
    if (files.length > 0) onadd(files)
  }
</script>

<div class="photos">
  {#if photos.length > 0}
    <ul class="thumbs">
      {#each photos as photo, i (photo)}
        <li>
          <img src={fileUrl(bookId, photo, 128)} alt="Reference {i + 1}" />
          <button type="button" class="btn small quiet" {disabled} aria-label="Remove photo" onclick={() => onremove(photo)}>Remove</button>
        </li>
      {/each}
    </ul>
  {/if}
  <input bind:this={input} id="photo-{uid}" class="visually-hidden" type="file" accept="image/png,image/jpeg,image/webp" multiple {disabled} onchange={picked} />
  <label class="btn small" class:disabled for="photo-{uid}">Add photos…</label>

  <p class="muted note">The photos of this {what} stay on this computer. The picture engine uses them to draw a likeness.</p>
</div>

<style>
  .photos {
    display: grid;
    gap: 0.5rem;
    justify-items: start;
  }
  .thumbs {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-wrap: wrap;
    gap: 0.6rem;
  }
  .thumbs li {
    display: grid;
    justify-items: center;
    gap: 0.2rem;
  }
  img {
    width: 5.5rem;
    height: 5.5rem;
    object-fit: cover;
    border-radius: var(--radius-s);
    border: 1px solid var(--border);
  }
  input:focus-visible + label.btn {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  label.btn.disabled {
    background: var(--disabled-bg);
    color: var(--text-muted);
    cursor: not-allowed;
  }
  .note {
    margin: 0;
    font-size: 0.85rem;
  }
</style>
