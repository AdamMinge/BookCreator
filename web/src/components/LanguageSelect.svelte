<script lang="ts">
  import { LANGUAGES } from '../lib/languages'

  let {
    id,
    name = undefined,
    value = $bindable(),
    invalid = false,
    describedby = undefined,
    onchange = undefined,
  }: {
    id: string
    name?: string
    /** The language code ("pl"), shown by name. */
    value: string
    invalid?: boolean
    describedby?: string
    onchange?: () => void
  } = $props()

  // A code from an older book or the settings that is not on the list stays selectable, by its code.
  const unlisted = $derived(value.trim() !== '' && !LANGUAGES.some((l) => l.code === value))
</script>

<select {id} {name} class="select" bind:value aria-invalid={invalid} aria-describedby={describedby} {onchange}>
  {#each LANGUAGES as language (language.code)}<option value={language.code}>{language.name}</option>{/each}
  {#if unlisted}<option {value}>{value} (other)</option>{/if}
</select>
