<script lang="ts">
  import { createAction } from '../lib/action.svelte'
  import { api } from '../lib/api'
  import { message } from '../lib/errors'
  import { fileUrl } from '../lib/files'
  import type { BookPayload, IllustrationsView } from '../lib/types'
  import { createViewSync } from '../lib/viewSync'

  // "Use in scenes": which pictures of the plan show a place or a thing. The ticks are the author's
  // own and are sent together, once, with Save: one change of the plan, so that only the pictures
  // whose list changed go out of date.
  interface Scene {
    illustration_id: string
    label: string
    /** The picture shows the item now. */
    uses: boolean
    /** The words of its scene include the item's name: the server lists these first. */
    mentions: boolean
  }

  let {
    bookId,
    subjectId,
    name,
    readOnly,
    refresh = '',
    onbook,
  }: {
    bookId: string
    subjectId: string
    name: string
    readOnly: boolean
    /** Changes when the plan or the pictures that use the item change: the list is fetched again. */
    refresh?: string
    onbook: (payload: BookPayload) => void
  } = $props()

  const mine = $derived(`/books/${encodeURIComponent(bookId)}/places/${encodeURIComponent(subjectId)}/scenes`)
  const uid = $derived(`scenes-${subjectId}`)
  const act = createAction()

  let open = $state(false)
  let scenes = $state<Scene[] | null>(null)
  let loadError = $state<string | null>(null)
  let ticked = $state<string[]>([])
  let saved = $state<string[]>([]) // the ticks the server has
  let notice = $state<string | null>(null)

  const dirty = $derived(ticked.length !== saved.length || ticked.some((id) => !saved.includes(id)))
  const using = $derived(saved.length)
  const guessed = $derived((scenes ?? []).some((s) => s.mentions))

  const sync = createViewSync<Scene[]>({
    fetch: () => api.get<Scene[]>(mine),
    take: (next) => {
      const was = saved
      const unchanged = ticked.length === was.length && ticked.every((id) => was.includes(id))
      scenes = next
      saved = next.filter((s) => s.uses).map((s) => s.illustration_id)
      if (unchanged) ticked = saved // untouched ticks follow the server; the author's own changes stay
      loadError = null
    },
    fail: (e) => (loadError = message(e, 'Could not load the pictures.')),
  })

  // What each picture shows, to tell the pages apart: its scene description and, when a version is
  // chosen, that picture. Without it the rows are still there, by their names.
  let shown = $state<Record<string, { description: string; path: string | null }>>({})
  const looks = createViewSync<IllustrationsView>({
    fetch: () => api.get<IllustrationsView>(`/books/${encodeURIComponent(bookId)}/illustrations`),
    take: (next) => {
      shown = Object.fromEntries(next.illustrations.map((i) => [i.id, { description: i.description, path: i.selected?.path ?? null }]))
    },
  })

  $effect(() => {
    refresh
    mine
    void sync.load()
    void looks.load()
  })

  const toggle = (id: string, on: boolean) => {
    notice = null
    ticked = on ? [...ticked, id] : ticked.filter((t) => t !== id)
  }

  const save = () =>
    act.run(async () => {
      // in the order of the list
      const ids = (scenes ?? []).map((s) => s.illustration_id).filter((id) => ticked.includes(id))
      const payload = await api.put<BookPayload>(mine, { illustration_ids: ids })
      sync.answered()
      saved = ticked
      notice = 'Saved. Pictures whose list of places and things changed are out of date now.'
      onbook(payload)
      await sync.load()
    })
</script>

<div class="scenes">
  <button type="button" class="btn small toggle" aria-expanded={open} aria-controls={uid} onclick={() => (open = !open)}>
    <span aria-hidden="true">{open ? '▾' : '▸'}</span>
    Use in scenes{scenes ? ` (${using} of ${scenes.length})` : ''}
  </button>

  {#if open}
    <div id={uid} class="panel" role="group" aria-label="Use in scenes">
      {#if loadError}<p class="banner error" role="alert">{loadError}</p>{/if}
      {#if scenes === null}
        <p class="muted">Loading the pictures…</p>
      {:else if scenes.length === 0}
        <p class="muted">There are no pictures yet. Plan the pages first (the Pages step); every page gets a picture.</p>
      {:else}
        <p class="muted help">
          Tick the pictures that show {name}.
          {#if guessed}
            Pictures that may mention {name} come first. That is only a guess from the words of their scene; nothing is ticked for you.
          {/if}
        </p>
        <ul>
          {#each scenes as scene (scene.illustration_id)}
            {@const look = shown[scene.illustration_id]}
            <li>
              {#if look?.path}
                <img class="thumb" src={fileUrl(bookId, look.path, 128)} alt="" loading="lazy" />
              {:else}
                <span class="thumb none" aria-hidden="true"></span>
              {/if}
              <div class="what">
                <label>
                  <input
                    type="checkbox"
                    checked={ticked.includes(scene.illustration_id)}
                    disabled={readOnly || act.working}
                    aria-describedby={look?.description ? `${uid}-${scene.illustration_id}` : undefined}
                    onchange={(e) => toggle(scene.illustration_id, e.currentTarget.checked)}
                  />
                  <span>{scene.label}</span>
                  {#if scene.mentions}<span class="badge">may mention {name}</span>{/if}
                </label>
                {#if look?.description}
                  <span id="{uid}-{scene.illustration_id}" class="muted line" title={look.description}>{look.description}</span>
                {/if}
              </div>
            </li>
          {/each}
        </ul>
        <div class="actions">
          <button type="button" class="btn small" disabled={readOnly || act.working || !dirty} onclick={save}>Save</button>
          {#if dirty}<span class="muted">Not saved yet.</span>{:else if notice}<span class="muted" role="status">{notice}</span>{/if}
        </div>
        {#if act.error}<p class="banner error" role="alert">{act.error}</p>{/if}
      {/if}
    </div>
  {/if}
</div>

<style>
  .scenes {
    display: grid;
    gap: var(--space-2);
    justify-items: start;
  }
  .panel {
    display: grid;
    gap: var(--space-2);
    width: 100%;
    padding: var(--space-3) var(--space-4);
    border: 1px solid var(--border);
    border-radius: var(--radius-s);
    background: var(--surface);
  }
  p {
    margin: 0;
  }
  .help {
    font-size: 0.9rem;
  }
  ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(22rem, 1fr));
    gap: var(--space-1) var(--space-4);
  }
  li {
    display: flex;
    gap: var(--space-2);
    align-items: center;
    min-width: 0;
  }
  .what {
    display: grid;
    min-width: 0;
  }
  .thumb {
    width: 3rem;
    height: 3rem;
    flex: none;
    object-fit: cover;
    border-radius: 6px;
    border: 1px solid var(--border);
  }
  .thumb.none {
    border-style: dashed;
    background: var(--surface-2);
  }
  .line {
    font-size: 0.85rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  label {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    padding: var(--space-1) 0;
  }
  .actions {
    display: flex;
    align-items: center;
    gap: var(--space-3);
    flex-wrap: wrap;
  }
</style>
