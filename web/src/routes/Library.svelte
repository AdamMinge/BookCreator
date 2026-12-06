<script lang="ts">
  import { onMount } from 'svelte'
  import ConfirmDialog from '../components/ConfirmDialog.svelte'
  import FolderInput from '../components/FolderInput.svelte'
  import { api, ApiError } from '../lib/api'
  import { hrefFor, navigate } from '../lib/stores'
  import type { LibraryBook } from '../lib/types'

  let books: LibraryBook[] = $state([])
  let loaded = $state(false)
  let message: string | null = $state(null)

  type Dialog =
    | { kind: 'locate'; book: LibraryBook }
    | { kind: 'open-folder' }
    | { kind: 'remove'; book: LibraryBook }
  let dialog: Dialog | null = $state(null)
  let folder = $state('')
  let dialogError: string | null = $state(null)

  function fail(e: unknown, fallback: string): string {
    return e instanceof Error ? e.message : fallback
  }

  async function load(): Promise<void> {
    try {
      books = (await api.get<{ books: LibraryBook[] }>('/library')).books
      message = null
    } catch (e) {
      message = fail(e, 'Could not load your books.')
    }
    loaded = true
  }
  onMount(load)

  async function openPath(path: string): Promise<boolean> {
    try {
      const opened = await api.post<{ book_id: string; read_only: boolean }>('/library/open', { path })
      navigate({ name: 'book', id: opened.book_id, step: null })
      return true
    } catch (e) {
      const text = fail(e, 'Could not open that book.')
      if (dialog) dialogError = text
      else message = text
      return false
    }
  }

  function ask(next: Dialog): void {
    dialog = next
    folder = ''
    dialogError = null
  }

  async function choose(id: string): Promise<void> {
    const current = dialog
    if (!current || id === 'close') {
      dialog = null
      return
    }
    dialogError = null
    try {
      if (current.kind === 'locate') {
        if (!folder.trim()) {
          dialogError = 'Enter the folder the book is in now.'
          return
        }
        await api.post('/library/relocate', { old: current.book.path, new: folder.trim() })
      } else if (current.kind === 'open-folder') {
        if (!folder.trim()) {
          dialogError = 'Enter the path of a book folder.'
          return
        }
        if (await openPath(folder.trim())) dialog = null
        return
      } else {
        await api.del('/library', { path: current.book.path, delete_files: id === 'delete' })
      }
      dialog = null
      await load()
    } catch (e) {
      dialogError = fail(e, 'That did not work.')
      if (e instanceof ApiError && e.status === 422 && e.fields) dialogError = Object.values(e.fields)[0]
    }
  }

  const initials = (title: string) => title.trim().slice(0, 1).toUpperCase() || '?'
</script>

<section class="library">
  <header>
    <div>
      <h1>Your books</h1>
      <p class="muted">Pick up where you left off, or start something new.</p>
    </div>
    <button type="button" class="btn" onclick={() => ask({ kind: 'open-folder' })}>Open folder…</button>
  </header>

  {#if message}<div class="banner error" role="alert">{message}</div>{/if}

  <ul class="grid">
    <li>
      <a class="card new" href={hrefFor({ name: 'new' })}>
        <span class="plus" aria-hidden="true">+</span>
        <span class="title">New book</span>
        <span class="muted">Start a picture book or comic</span>
      </a>
    </li>
    {#each books as book (book.path)}
      <li>
        <article class="card book" class:missing={book.missing}>
          <div class="cover" aria-hidden="true">
            {#if book.cover_url}
              <img src={book.cover_url} alt="" loading="lazy" />
            {:else}
              <span>{initials(book.title)}</span>
            {/if}
          </div>
          <div class="info">
            <h2 title={book.title}>{book.title}</h2>
            <p class="muted">{book.format_name}</p>
            {#if book.test_mode}
              <p><span class="badge test" title="Made with the fake providers (development only). Nothing in it is real.">Made in test mode</span></p>
            {/if}
            {#if book.missing}
              <p><span class="badge missing">Missing</span></p>
            {:else}
              <p class="progress">{book.progress_label}</p>
            {/if}
            {#if book.content_pages}
              <p class="muted">{book.content_pages} {book.content_pages === 1 ? 'page' : 'pages'}</p>
            {/if}
          </div>
          <div class="actions">
            {#if book.missing}
              <button type="button" class="btn small" aria-label="Locate… {book.title}" onclick={() => ask({ kind: 'locate', book })}>
                Locate…
              </button>
            {:else}
              <button type="button" class="btn small primary" aria-label="Open {book.title}" onclick={() => openPath(book.path)}>
                Open
              </button>
            {/if}
            <button type="button" class="btn small quiet" aria-label="Remove… {book.title}" onclick={() => ask({ kind: 'remove', book })}>
              Remove…
            </button>
          </div>
        </article>
      </li>
    {/each}
  </ul>

  {#if loaded && books.length === 0 && !message}
    <p class="muted empty">No books yet. Create your first one with the New book card.</p>
  {/if}
</section>

{#if dialog?.kind === 'locate'}
  <ConfirmDialog
    title="Locate “{dialog.book.title}”"
    message="Tell BookCreator where this book’s folder is now."
    dismissId="close"
    onchoose={choose}
    choices={[
      { id: 'close', label: 'Cancel' },
      { id: 'locate', label: 'Locate', kind: 'primary' },
    ]}
  >
    {@render folderField()}
  </ConfirmDialog>
{:else if dialog?.kind === 'open-folder'}
  <ConfirmDialog
    title="Open a book folder"
    message="Enter the folder of a book you made earlier or received from someone."
    dismissId="close"
    onchoose={choose}
    choices={[
      { id: 'close', label: 'Cancel' },
      { id: 'open', label: 'Open', kind: 'primary' },
    ]}
  >
    {@render folderField()}
  </ConfirmDialog>
{:else if dialog?.kind === 'remove'}
  <ConfirmDialog
    title="Remove “{dialog.book.title}”?"
    message="Removing a book from the library keeps its folder and files. Deleting the folder cannot be undone."
    dismissId="close"
    onchoose={choose}
    choices={[
      { id: 'close', label: 'Keep it' },
      { id: 'remove', label: 'Remove from library', kind: 'primary' },
      { id: 'delete', label: 'Delete the folder too', kind: 'danger' },
    ]}
  >
    {#if dialogError}<p class="dialog-error" role="alert">{dialogError}</p>{/if}
  </ConfirmDialog>
{/if}

{#snippet folderField()}
  <label class="folder-label" for="library-folder">Folder</label>
  <FolderInput
    id="library-folder"
    name="folder"
    bind:value={folder}
    placeholder="/home/you/Documents/BookCreator/my-book"
    invalid={!!dialogError}
    describedby={dialogError ? 'library-folder-error' : undefined}
    onkeydown={(e) => e.key === 'Enter' && choose(dialog?.kind === 'locate' ? 'locate' : 'open')}
  />
  {#if dialogError}<p id="library-folder-error" class="dialog-error" role="alert">{dialogError}</p>{/if}
{/snippet}

<style>
  .badge.test {
    background: #fff3c4;
    color: #5c4400;
  }
  .library {
    max-width: 72rem;
    margin: 0 auto;
    padding: 2rem 2rem 3rem;
    display: grid;
    gap: 1.5rem;
  }
  header {
    display: flex;
    justify-content: space-between;
    align-items: flex-end;
    gap: 1rem;
  }
  .grid {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(15rem, 1fr));
    gap: 1.25rem;
  }
  .card {
    height: 100%;
  }
  .new {
    display: grid;
    gap: 0.35rem;
    align-content: center;
    justify-items: center;
    min-height: 20rem;
    border: 2px dashed var(--line-strong);
    box-shadow: none;
    background: transparent;
    color: var(--ink);
    text-decoration: none;
    text-align: center;
  }
  .new:hover {
    border-color: var(--accent);
    background: var(--accent-soft);
  }
  .plus {
    display: grid;
    place-items: center;
    width: 3.5rem;
    height: 3.5rem;
    border-radius: 50%;
    background: var(--accent);
    color: #fff;
    font-size: 2rem;
    line-height: 1;
  }
  .title {
    font-weight: 650;
    font-size: 1.1rem;
  }
  .book {
    display: grid;
    grid-template-rows: auto 1fr auto;
    overflow: hidden;
  }
  .book.missing {
    opacity: 0.85;
    border-style: dashed;
  }
  .cover {
    aspect-ratio: 4 / 3;
    display: grid;
    place-items: center;
    background: linear-gradient(135deg, #dfe3fb, #f6e6d8);
    color: var(--accent);
    font-size: 3.5rem;
    font-weight: 700;
    overflow: hidden;
  }
  .cover img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .missing .cover {
    background: var(--surface-2);
    color: var(--ink-3);
  }
  .info {
    padding: 0.9rem 1rem 0.4rem;
    display: grid;
    gap: 0.2rem;
    align-content: start;
  }
  h2 {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .progress {
    font-weight: 550;
    color: var(--done);
  }
  .actions {
    display: flex;
    gap: 0.4rem;
    padding: 0.5rem 1rem 1rem;
  }
  .empty {
    text-align: center;
  }
  .folder-label {
    font-weight: 600;
    font-size: 0.9rem;
    display: block;
    margin-bottom: 0.3rem;
  }
  .dialog-error {
    color: var(--danger);
    font-size: 0.9rem;
    margin-top: 0.4rem;
  }
</style>
