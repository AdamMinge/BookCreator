<script lang="ts">
  import { fileUrl } from '../lib/files'

  let {
    bookId,
    photos,
    useWithOpenai,
    imageProvider,
    what = 'character',
    disabled = false,
    onadd,
    onremove,
    ontoggle,
  }: {
    bookId: string
    photos: string[]
    useWithOpenai: boolean
    imageProvider: 'openai' | 'local'
    /** What the photos show: "character", "place" or "thing". */
    what?: string
    disabled?: boolean
    onadd: (files: File[]) => void
    onremove: (path: string) => void
    ontoggle: (value: boolean) => void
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

  {#if imageProvider === 'openai'}
    <label class="toggle">
      <input type="checkbox" checked={useWithOpenai} {disabled} onchange={(e) => ontoggle(e.currentTarget.checked)} />
      Use photos with OpenAI
    </label>
    <p class="muted note">
      {#if useWithOpenai}
        The photos of this {what} are sent to OpenAI to draw a likeness.
      {:else}
        The photos stay on this computer. Designs are drawn from the description only.
      {/if}
    </p>
  {:else}
    <p class="muted note">The local image engine uses the photos on this computer. They are never sent anywhere.</p>
  {/if}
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
    border-radius: var(--radius-sm);
    border: 1px solid var(--line);
  }
  input:focus-visible + label.btn {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  label.btn.disabled {
    background: var(--disabled-bg);
    color: var(--ink-3);
    cursor: not-allowed;
  }
  .toggle {
    display: inline-flex;
    gap: 0.4rem;
    align-items: center;
    font-weight: 550;
  }
  .note {
    margin: 0;
    font-size: 0.85rem;
  }
</style>
