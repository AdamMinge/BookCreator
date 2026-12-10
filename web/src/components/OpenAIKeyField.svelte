<script lang="ts">
  // The author's OpenAI key. The server keeps it (in the system keyring) and never sends it back:
  // this field only ever shows whether there is one, and its last characters.
  import { onMount } from 'svelte'
  import { api, ApiError } from '../lib/api'
  import type { OpenAIKeyStatus } from '../lib/types'
  import FormField from './FormField.svelte'

  let status: OpenAIKeyStatus | null = $state(null)
  let typed = $state('')
  let busy = $state(false)
  let problem: string | null = $state(null)

  const words = $derived.by(() => {
    if (!status) return ''
    if (!status.saved) return 'No key is saved yet.'
    const ends = status.hint ? ` (it ends in ${status.hint})` : ''
    return status.where === 'session'
      ? `The key${ends} is kept only until you close BookCreator: your system’s keyring did not take it.`
      : `Saved in your system’s keyring${ends}.`
  })

  async function act(call: () => Promise<OpenAIKeyStatus>, fallback: string): Promise<void> {
    busy = true
    problem = null
    try {
      status = await call()
      typed = ''
    } catch (e) {
      const refused = e instanceof ApiError ? e.fields?.value : undefined
      problem = refused ?? (e instanceof Error ? e.message : fallback)
    } finally {
      busy = false
    }
  }

  const save = () => {
    if (!busy && typed.trim()) void act(() => api.put<OpenAIKeyStatus>('/openai-key', { value: typed }), 'The key could not be saved.')
  }
  const remove = () => act(() => api.del<OpenAIKeyStatus>('/openai-key'), 'The key could not be removed.')

  onMount(async () => {
    try {
      status = await api.get<OpenAIKeyStatus>('/openai-key')
    } catch (e) {
      problem = e instanceof Error ? e.message : 'The key could not be checked.'
    }
  })
</script>

<div class="key">
  <FormField label="OpenAI API key" id="s-openai-key" error={problem} hint="Make one at platform.openai.com. It is billed by use, apart from a ChatGPT subscription.">
    {#snippet children({ id, invalid, describedby })}
      <div class="row">
        <input
          {id}
          class="input"
          type="password"
          autocomplete="off"
          spellcheck="false"
          placeholder={status?.saved ? 'Paste a new key to replace it' : 'sk-…'}
          bind:value={typed}
          aria-invalid={invalid}
          aria-describedby={describedby}
          onkeydown={(e) => e.key === 'Enter' && (e.preventDefault(), save())}
        />
        <button type="button" class="btn" disabled={busy || !typed.trim()} onclick={save}>Save key</button>
        {#if status?.saved}<button type="button" class="btn quiet" disabled={busy} onclick={remove}>Remove key</button>{/if}
      </div>
    {/snippet}
  </FormField>
  <p class="muted" role="status">{words}</p>
</div>

<style>
  .key {
    display: grid;
    gap: 0.4rem;
  }
  .row {
    display: flex;
    flex-wrap: wrap;
    gap: 0.6rem;
  }
  .row .input {
    flex: 1 1 16rem;
  }
  p {
    margin: 0;
  }
</style>
