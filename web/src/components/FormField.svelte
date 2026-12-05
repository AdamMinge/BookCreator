<script lang="ts">
  import type { Snippet } from 'svelte'
  import FieldError from './FieldError.svelte'

  let {
    label,
    id,
    error = null,
    hint = '',
    children,
  }: {
    label: string
    id: string
    error?: string | null
    hint?: string
    children: Snippet<[{ id: string; invalid: boolean; describedby: string | undefined }]>
  } = $props()

  const describedby = $derived(
    [hint ? `${id}-hint` : '', error ? `${id}-error` : ''].filter(Boolean).join(' ') || undefined,
  )
</script>

<div class="field">
  <label for={id}>{label}</label>
  {@render children({ id, invalid: !!error, describedby })}
  {#if hint}<p id="{id}-hint" class="hint">{hint}</p>{/if}
  <FieldError id="{id}-error" message={error} />
</div>

<style>
  .field {
    display: grid;
    gap: 0.3rem;
    align-content: start;
  }
  label {
    font-weight: 600;
    font-size: 0.9rem;
  }
  .hint {
    color: var(--ink-3);
    font-size: 0.85rem;
  }
</style>
