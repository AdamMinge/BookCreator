<script lang="ts">
  // The local AI engine (an Ollama the app downloads and runs itself) and its models.
  // Nothing downloads unless the author presses an Install button, which shows the size.
  import { onDestroy, onMount } from 'svelte'
  import { api } from '../lib/api'
  import { subscribe } from '../lib/events'
  import type { EngineModelStatus, EngineStatus } from '../lib/types'

  let { checkPictures = true }: { checkPictures?: boolean } = $props()

  const HINT = 'Checks each new picture for the right characters and remakes it if they are wrong (up to 2 more times).'

  let engine: EngineStatus | null = $state(null)
  let problem: string | null = $state(null)
  let busy = $state(false)
  // svelte-ignore state_referenced_locally
  let checking: boolean = $state(checkPictures) // the switch; saved at once when changed

  const usable = $derived.by(() => engine != null && (engine.installed || engine.source === 'system'))
  const checker = $derived.by(() => engine?.models.find((m) => m.purpose === 'checker') ?? null)

  function gb(bytes: number): string {
    return `${(bytes / 1e9).toFixed(1)} GB`
  }

  const STATE_WORDS: Record<EngineStatus['state'], string> = {
    not_installed: 'Not installed',
    installing: 'Installing…',
    stopped: 'Installed (starts when needed)',
    starting: 'Starting…',
    running: 'Running',
    failed: 'Did not work',
  }

  async function load(): Promise<void> {
    try {
      engine = await api.get<EngineStatus>('/engine')
    } catch (e) {
      problem = e instanceof Error ? e.message : 'The engine’s state could not be read.'
    }
  }

  async function act(call: () => Promise<EngineStatus>, fallback: string): Promise<void> {
    busy = true
    problem = null
    try {
      engine = await call()
    } catch (e) {
      problem = e instanceof Error ? e.message : fallback
    } finally {
      busy = false
    }
  }

  const install = () => act(() => api.post<EngineStatus>('/engine/install'), 'The install could not start.')
  const cancelInstall = () => act(() => api.del<EngineStatus>('/engine/install'), 'The install could not be stopped.')
  const pull = (id: string) => act(() => api.post<EngineStatus>(`/engine/models/${id}`), 'The download could not start.')
  const remove = (id: string) => act(() => api.del<EngineStatus>(`/engine/models/${id}`), 'This could not be done.')
  // its own route: a Cancel that comes just after the download finished must not remove the model
  const cancelPull = (id: string) =>
    act(() => api.del<EngineStatus>(`/engine/models/${id}/pull`), 'The download could not be stopped.')

  async function toggleChecks(value: boolean): Promise<void> {
    checking = value
    problem = null
    try {
      await api.put('/settings', { check_pictures: value })
    } catch (e) {
      checking = !value
      problem = e instanceof Error ? e.message : 'The setting could not be saved.'
    }
  }

  function modelWords(model: EngineModelStatus): string {
    if (model.state === 'installed') return 'Installed'
    if (model.state === 'pulling') return 'Downloading…'
    return 'Not installed'
  }

  let unsubscribe: (() => void) | undefined
  onMount(() => {
    unsubscribe = subscribe(null, (event) => {
      if (event.type === 'engine' && engine) {
        const was = engine.state
        const { type: _, ...rest } = event
        engine = { ...engine, ...(rest as Partial<EngineStatus>) }
        if (was === 'installing' && engine.state !== 'installing') void load() // the models may read differently now
      } else if (event.type === 'engine_model' && engine) {
        const { type: _, model: id, ...rest } = event
        engine = {
          ...engine,
          models: engine.models.map((m) => (m.id === id ? { ...m, ...(rest as Partial<EngineModelStatus>) } : m)),
        }
      }
    })
    void load()
  })
  onDestroy(() => unsubscribe?.())
</script>

<section class="card section engine" aria-labelledby="engine-title">
  <h2 id="engine-title">Local AI engine</h2>
  <p class="muted">Runs AI models on this computer (Ollama, set up by BookCreator). Pictures and text sent to it stay here.</p>

  {#if engine}
    <dl>
      <dt>Engine</dt>
      <dd>
        <span class:ok={engine.state === 'running' || engine.state === 'stopped'} class:bad={engine.state === 'failed'}>
          {STATE_WORDS[engine.state]}
        </span>
        {#if engine.source === 'system'}<span class="muted">(the Ollama already on this computer)</span>{/if}
      </dd>
    </dl>

    {#if engine.state === 'installing'}
      <div class="progress">
        <progress max={Math.max(engine.total, 1)} value={engine.done} aria-label="Engine download"></progress>
        <span role="status">{gb(engine.done)} of {gb(engine.total)}{engine.message ? `. ${engine.message}` : ''}</span>
        <button type="button" class="btn" disabled={busy} onclick={cancelInstall}>Cancel install</button>
      </div>
    {:else if engine.message}
      <p class:bad={engine.state === 'failed'} role="status">{engine.message}</p>
    {/if}

    {#if !engine.installed && engine.source === 'app' && engine.state !== 'installing'}
      <div class="actions">
        <button type="button" class="btn primary" disabled={busy} onclick={install}>Install ({gb(engine.download_bytes)})</button>
        <span class="muted">Into the cache folder; no administrator rights needed.</span>
      </div>
    {/if}

    {#if usable}
      <ul class="models" aria-label="Models">
        {#each engine.models as model (model.id)}
          <li>
            <span class="name">{model.name}</span>
            <span class="muted">{gb(model.bytes)}</span>
            {#if model.state === 'pulling'}
              <progress max={Math.max(model.total, 1)} value={model.done} aria-label={`${model.name} download`}></progress>
              <span role="status">{gb(model.done)} of {gb(model.total)}</span>
              <button type="button" class="btn" disabled={busy} onclick={() => cancelPull(model.id)}>Cancel download</button>
            {:else}
              <span class:ok={model.installed}>{modelWords(model)}</span>
              {#if model.installed}
                <button type="button" class="btn" disabled={busy} onclick={() => remove(model.id)}>Remove</button>
              {:else}
                <button type="button" class="btn primary" disabled={busy} onclick={() => pull(model.id)}>Install ({gb(model.bytes)})</button>
              {/if}
            {/if}
            {#if model.state === 'failed' && model.message}<p class="bad row-note" role="status">{model.message}</p>{/if}
          </li>
        {/each}
      </ul>
    {/if}

    {#if checker?.installed}
      <div class="switch">
        <label>
          <input
            type="checkbox"
            role="switch"
            checked={checking}
            aria-describedby="check-pictures-hint"
            onchange={(e) => toggleChecks(e.currentTarget.checked)}
          />
          Check pictures
        </label>
        <p id="check-pictures-hint" class="muted">{HINT}</p>
      </div>
    {/if}
  {/if}

  {#if problem}<p class="bad" role="alert">{problem}</p>{/if}
</section>

<style>
  .engine {
    padding: 1.25rem;
    display: grid;
    gap: 0.9rem;
  }
  h2 {
    margin: 0;
  }
  dl {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: 0.3rem 1rem;
    margin: 0;
  }
  dt {
    font-weight: 600;
  }
  dd {
    margin: 0;
    display: flex;
    gap: 0.5rem;
    flex-wrap: wrap;
  }
  .progress,
  .actions {
    display: flex;
    align-items: center;
    gap: 0.9rem;
    flex-wrap: wrap;
  }
  progress {
    width: 16rem;
  }
  .models {
    list-style: none;
    margin: 0;
    padding: 0.9rem 0 0;
    border-top: 1px solid var(--line);
    display: grid;
    gap: 0.6rem;
  }
  .models li {
    display: flex;
    align-items: center;
    gap: 0.9rem;
    flex-wrap: wrap;
  }
  .name {
    font-weight: 600;
    min-width: 9rem;
  }
  .row-note {
    flex-basis: 100%;
  }
  .switch {
    display: grid;
    gap: 0.25rem;
  }
  .switch label {
    display: flex;
    gap: 0.5rem;
    align-items: center;
    font-weight: 600;
  }
  .ok {
    color: var(--done);
  }
  .bad {
    color: var(--danger);
  }
  p {
    margin: 0;
  }
</style>
