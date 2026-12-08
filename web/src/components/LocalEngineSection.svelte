<script lang="ts">
  // The local GPU engine's readiness: packages, GPU, model files, and the model download.
  // Nothing downloads unless the author clicks Download and confirms the size shown.
  import { onDestroy, onMount } from 'svelte'
  import { api } from '../lib/api'
  import { subscribe } from '../lib/events'
  import type { LocalDownload, LocalReadiness, ModelStatus } from '../lib/types'
  import ConfirmDialog from './ConfirmDialog.svelte'

  let { auto = false }: { auto?: boolean } = $props()

  let ready: LocalReadiness | null = $state(null)
  let download: LocalDownload | null = $state(null)
  let checking = $state(false)
  let problem: string | null = $state(null)
  let confirming = $state(false)

  const status: ModelStatus | null = $derived.by(() => (ready ? (Object.values(ready.models)[0] ?? 'missing') : null))
  const running = $derived.by(() => download?.state === 'running')

  function gb(bytes: number): string {
    return `${(bytes / 1e9).toFixed(1)} GB`
  }

  async function check(): Promise<void> {
    checking = true
    problem = null
    try {
      ready = await api.get<LocalReadiness>('/local/readiness')
      download = ready.download
    } catch (e) {
      problem = e instanceof Error ? e.message : 'The check could not run.'
    } finally {
      checking = false
    }
  }

  async function start(): Promise<void> {
    confirming = false
    if (!ready) return
    problem = null
    try {
      download = await api.post<LocalDownload>('/local/download', { size_bytes: ready.download_bytes })
    } catch (e) {
      problem = e instanceof Error ? e.message : 'The download could not start.'
    }
  }

  async function cancel(): Promise<void> {
    try {
      download = await api.post<LocalDownload>('/local/download/cancel')
    } catch (e) {
      problem = e instanceof Error ? e.message : 'The download could not be stopped.'
    }
  }

  let unsubscribe: (() => void) | undefined
  onMount(() => {
    unsubscribe = subscribe(null, (event) => {
      if (event.type !== 'local_download') return
      const was = download?.state
      download = event as unknown as LocalDownload
      if (was === 'running' && download.state !== 'running') void check() // the model's status changed
    })
    if (auto) void check()
  })
  onDestroy(() => unsubscribe?.())

  const MODEL_WORDS: Record<ModelStatus, string> = {
    ready: 'Downloaded',
    partial: 'Partly downloaded',
    missing: 'Not downloaded',
  }
</script>

<section class="local" aria-labelledby="local-title">
  <h3 id="local-title">Local GPU engine</h3>
  <p class="muted">
    {ready?.engine ?? 'FLUX.2 klein 4B'} runs on this computer’s NVIDIA GPU; pictures and photos stay here.
  </p>

  {#if ready}
    <dl>
      <dt>Packages</dt>
      <dd>
        {#if ready.deps}
          Installed
        {:else}
          <span class="bad">Missing{ready.missing.length ? `: ${ready.missing.join(', ')}` : ''}.</span>
          In the BookCreator folder, run <code>{ready.install_command}</code>, then restart BookCreator.
        {/if}
      </dd>
      <dt>GPU</dt>
      <dd>
        {#if ready.gpu}{ready.gpu}{ready.vram_gb ? ` (${ready.vram_gb} GB)` : ''}{:else if ready.deps}<span class="bad">No NVIDIA GPU found</span>{:else}Not checked (packages missing){/if}
      </dd>
      <dt>Model</dt>
      <dd>
        {status ? MODEL_WORDS[status] : ''}
        {#if status !== 'ready'}<span class="muted">({gb(ready.download_bytes)} download)</span>{/if}
      </dd>
    </dl>
    <p class:ok={ready.ready} class:bad={!ready.ready} role="status">{ready.message}</p>
  {/if}

  {#if running && download}
    <div class="progress">
      <progress max={Math.max(download.total, 1)} value={download.done} aria-label="Model download"></progress>
      <span role="status">{gb(download.done)} of {gb(download.total)}</span>
      <button type="button" class="btn" onclick={cancel}>Cancel download</button>
    </div>
  {:else if download && (download.state === 'cancelled' || download.state === 'failed') && download.message}
    <p class:bad={download.state === 'failed'} role="status">{download.message}</p>
  {/if}

  {#if problem}<p class="bad" role="alert">{problem}</p>{/if}

  <div class="actions">
    <button type="button" class="btn" disabled={checking || running} onclick={check}>
      {checking ? 'Checking…' : ready ? 'Check again' : 'Check local GPU'}
    </button>
    {#if ready && status !== 'ready' && !running}
      <button
        type="button"
        class="btn primary"
        disabled={!ready.deps}
        onclick={() => (confirming = true)}
      >
        {status === 'partial' ? 'Continue download…' : 'Download model…'}
      </button>
    {/if}
  </div>
</section>

{#if confirming && ready}
  <ConfirmDialog
    title="Download the local model?"
    message={`${ready.engine} is about ${gb(ready.download_bytes)}. It goes into the cache folder and stays there until you delete it. You can cancel and continue later.`}
    dismissId="no"
    onchoose={(id) => (id === 'yes' ? start() : (confirming = false))}
    choices={[
      { id: 'no', label: 'Not now' },
      { id: 'yes', label: `Download ${gb(ready.download_bytes)}`, kind: 'primary' },
    ]}
  />
{/if}

<style>
  .local {
    display: grid;
    gap: 0.6rem;
    border-top: 1px solid var(--border);
    padding-top: 0.9rem;
  }
  h3 {
    margin: 0;
    font-size: 1rem;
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
  .ok {
    color: var(--tone-done-fg);
  }
  .bad {
    color: var(--tone-bad-fg);
  }
  p {
    margin: 0;
  }
</style>
