<script lang="ts">
  import { onMount } from 'svelte'
  import FieldError from './FieldError.svelte'
  import { api, ApiError } from '../lib/api'
  import type { SecretInfo } from '../lib/types'

  const KEYS = [
    { name: 'anthropic_api_key', label: 'Anthropic API key' },
    { name: 'openai_api_key', label: 'OpenAI API key' },
  ]

  let secrets: Record<string, SecretInfo> = $state({})
  let keyringAvailable = $state(true)
  let loadError: string | null = $state(null)
  let typed: Record<string, string> = $state({})
  let errors: Record<string, string> = $state({})
  let noKeyring: Record<string, boolean> = $state({})
  let busy: string | null = $state(null)

  const SOURCE_WORDS = {
    env: 'from environment',
    keyring: 'saved in the system keyring',
    session: 'this session only',
  }

  onMount(async () => {
    try {
      const answer = await api.get<{ keyring_available: boolean; secrets: Record<string, SecretInfo> }>('/secrets')
      secrets = answer.secrets
      keyringAvailable = answer.keyring_available
    } catch (e) {
      loadError = e instanceof Error ? e.message : 'Could not read the saved keys.'
    }
  })

  async function save(name: string, persist: boolean): Promise<void> {
    const value = typed[name] ?? ''
    errors[name] = ''
    if (!value.trim()) {
      errors[name] = 'Paste the key first.'
      return
    }
    busy = name
    try {
      secrets[name] = await api.put<SecretInfo>(`/secrets/${name}`, { value, persist })
      typed[name] = ''
      noKeyring[name] = false
    } catch (e) {
      if (e instanceof ApiError && e.code === 'no_keyring') {
        noKeyring[name] = true
        errors[name] = `${e.message.replace(/\.?$/, ".")} You can keep the key for this session only; it is forgotten when you quit.`
      } else if (e instanceof ApiError && e.status === 422 && e.fields) {
        errors[name] = Object.values(e.fields)[0] ?? 'That key is not valid.'
      } else {
        errors[name] = e instanceof Error ? e.message : 'Could not save the key.'
      }
    } finally {
      busy = null
    }
  }

  async function remove(name: string): Promise<void> {
    busy = name
    errors[name] = ''
    try {
      secrets[name] = await api.del<SecretInfo>(`/secrets/${name}`)
    } catch (e) {
      errors[name] = e instanceof Error ? e.message : 'Could not remove the key.'
    } finally {
      busy = null
    }
  }
</script>

<section class="card section" aria-labelledby="keys-title">
  <h2 id="keys-title">API keys</h2>
  <p class="muted">
    Keys are kept in your system keyring and are never written into books, exports or logs.
    {#if !keyringAvailable}No keyring was found on this computer, so a key can only be kept for this session.{/if}
  </p>
  {#if loadError}<div class="banner error" role="alert">{loadError}</div>{/if}
  {#each KEYS as key (key.name)}
    {@const info = secrets[key.name]}
    {@const fromEnv = info?.source === 'env'}
    <div class="key" role="group" aria-label="{key.label} settings">
      <label for="key-{key.name}">{key.label}</label>
      <div class="status" aria-live="polite">
        {#if info?.source}
          <span class="badge done">{SOURCE_WORDS[info.source]}</span>
          {#if info.hint}<span class="muted">ending in {info.hint}</span>{/if}
        {:else if info}
          <span class="badge">not set</span>
        {/if}
      </div>
      <div class="row">
        <input
          id="key-{key.name}"
          class="input"
          type="password"
          autocomplete="off"
          placeholder={fromEnv ? 'Set by an environment variable' : 'Paste a key'}
          disabled={fromEnv}
          bind:value={typed[key.name]}
          aria-describedby="key-{key.name}-error"
          aria-invalid={!!errors[key.name]}
        />
        <button type="button" class="btn" disabled={fromEnv || busy === key.name} onclick={() => save(key.name, true)}>Save key</button>
        {#if noKeyring[key.name]}
          <button type="button" class="btn" disabled={busy === key.name} onclick={() => save(key.name, false)}>Use for this session only</button>
        {/if}
        {#if info && (info.source === 'keyring' || info.source === 'session')}
          <button type="button" class="btn danger" disabled={busy === key.name} onclick={() => remove(key.name)}>Remove</button>
        {/if}
      </div>
      <FieldError id="key-{key.name}-error" message={errors[key.name]} />
    </div>
  {/each}
</section>

<style>
  .section {
    padding: 1.25rem;
    display: grid;
    gap: 0.9rem;
  }
  .key {
    display: grid;
    gap: 0.3rem;
  }
  label {
    font-weight: 600;
    font-size: 0.9rem;
  }
  .status {
    display: flex;
    gap: 0.5rem;
    align-items: center;
    min-height: 1.4rem;
  }
  .row {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
  }
  .row .input {
    flex: 1 1 18rem;
    width: auto;
  }
</style>
