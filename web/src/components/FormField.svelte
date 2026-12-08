<script lang="ts">
  import type { Snippet } from 'svelte'
  import FieldError from './FieldError.svelte'

  let {
    label,
    id,
    error = null,
    hint = '',
    plain = undefined,
    children,
  }: {
    label: string
    id: string
    error?: string | null
    hint?: string
    /** Read-only: the value is shown as plain, wrapping text under its label instead of as a disabled control. */
    plain?: string
    children: Snippet<[{ id: string; invalid: boolean; describedby: string | undefined }]>
  } = $props()

  const describedby = $derived(
    [hint ? `${id}-hint` : '', error ? `${id}-error` : ''].filter(Boolean).join(' ') || undefined,
  )
</script>

{#if plain !== undefined}
  <dl class="field">
    <dt>{label}</dt>
    <dd class="plain">{plain.trim() === '' ? '–' : plain}</dd>
  </dl>
{:else}
  <div class="field">
    <label for={id}>{label}</label>
    {@render children({ id, invalid: !!error, describedby })}
    {#if hint}<p id="{id}-hint" class="hint">{hint}</p>{/if}
    <FieldError id="{id}-error" message={error} />
  </div>
{/if}

<style>
  .field {
    display: grid;
    gap: 0.3rem;
    align-content: start;
  }
  label,
  dt {
    font-weight: 600;
    font-size: 0.9rem;
  }
  dl {
    margin: 0;
  }
  dd {
    margin: 0;
  }
  /* Whole value, wrapping, with the line breaks it was written with. */
  .plain {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
  .hint {
    color: var(--text-muted);
    font-size: 0.85rem;
  }
</style>
