<script lang="ts">
  import { onMount } from 'svelte'
  import ConfirmDialog from './ConfirmDialog.svelte'
  import { api } from '../lib/api'
  import type { FormatPresetInfo, PresetKind, StylePresetInfo } from '../lib/types'

  type Preset = (FormatPresetInfo | StylePresetInfo) & Record<string, unknown>
  interface Row {
    kind: PresetKind
    preset: Preset
  }

  let rows: Row[] = $state([])
  let error: string | null = $state(null)
  let askDelete: Row | null = $state(null)

  async function load(): Promise<void> {
    try {
      const answer = await api.get<{ styles: Preset[]; formats: Preset[] }>('/presets')
      rows = [
        ...answer.formats.map((preset) => ({ kind: 'format' as const, preset })),
        ...answer.styles.map((preset) => ({ kind: 'style' as const, preset })),
      ]
    } catch (e) {
      error = e instanceof Error ? e.message : 'Could not load the presets.'
    }
  }
  onMount(load)

  function freeId(base: string): string {
    const taken = new Set(rows.map((r) => r.preset.id))
    let id = `${base}-copy`
    for (let n = 2; taken.has(id); n++) id = `${base}-copy-${n}`
    return id
  }

  async function duplicate(row: Row): Promise<void> {
    const { builtin: _b, user: _u, ...body } = row.preset
    const id = freeId(row.preset.id)
    try {
      error = null
      await api.put(`/presets/${row.kind}/${id}`, { ...body, id, name: `${row.preset.name} copy` })
      await load()
    } catch (e) {
      error = e instanceof Error ? e.message : 'Could not duplicate the preset.'
    }
  }

  async function remove(row: Row): Promise<void> {
    askDelete = null
    try {
      error = null
      await api.del(`/presets/${row.kind}/${row.preset.id}`)
      await load()
    } catch (e) {
      error = e instanceof Error ? e.message : 'Could not delete the preset.'
    }
  }

  async function openFolder(): Promise<void> {
    try {
      error = null
      await api.post('/presets/open-folder')
    } catch (e) {
      error = e instanceof Error ? e.message : 'Could not open the folder.'
    }
  }
</script>

<section class="card section" aria-labelledby="presets-title">
  <div class="head">
    <h2 id="presets-title">Presets</h2>
    <button type="button" class="btn small" onclick={openFolder}>Open presets folder</button>
  </div>
  <p class="muted">Formats and art styles to start new books from. A preset you change later never changes a book that already uses it.</p>
  {#if error}<div class="banner error" role="alert">{error}</div>{/if}
  <ul>
    {#each rows as row (row.kind + row.preset.id)}
      <li>
        <span class="kind badge">{row.kind === 'format' ? 'Format' : 'Style'}</span>
        <span class="name">{row.preset.name}</span>
        {#if row.preset.user}<span class="badge">{row.preset.builtin ? 'Your version' : 'Yours'}</span>{/if}
        <span class="spacer"></span>
        <button type="button" class="btn small" aria-label="Duplicate {row.preset.name}" onclick={() => duplicate(row)}>
          Duplicate
        </button>
        {#if row.preset.user}
          <button type="button" class="btn small danger" aria-label="{row.preset.builtin ? 'Restore built-in' : 'Delete'} {row.preset.name}" onclick={() => (askDelete = row)}>
            {row.preset.builtin ? 'Restore built-in' : 'Delete'}
          </button>
        {/if}
      </li>
    {/each}
  </ul>
</section>

{#if askDelete}
  {@const row = askDelete}
  <ConfirmDialog
    title={row.preset.builtin ? `Restore the built-in “${row.preset.name}”?` : `Delete “${row.preset.name}”?`}
    message="Books that already use it keep their own copy."
    dismissId="no"
    onchoose={(id) => (id === 'yes' ? remove(row) : (askDelete = null))}
    choices={[
      { id: 'no', label: 'Keep it' },
      { id: 'yes', label: row.preset.builtin ? 'Restore built-in' : 'Delete', kind: 'danger' },
    ]}
  />
{/if}

<style>
  .section {
    padding: 1.25rem;
    display: grid;
    gap: 0.9rem;
  }
  .head {
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
  }
  li {
    display: flex;
    align-items: center;
    gap: 0.6rem;
    padding: 0.5rem 0;
    border-top: 1px solid var(--line);
  }
  .kind {
    min-width: 4rem;
    justify-content: center;
  }
  .name {
    font-weight: 550;
  }
  .spacer {
    flex: 1;
  }
</style>
