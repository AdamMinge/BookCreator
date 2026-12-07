<script lang="ts">
  import { LANGUAGES } from '../lib/languages'
  import Select from './Select.svelte'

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
  const options = $derived([
    ...LANGUAGES.map((l) => ({ value: l.code, label: l.name })),
    ...(unlisted ? [{ value, label: `${value} (other)` }] : []),
  ])
</script>

<Select {id} {name} bind:value {options} searchable {invalid} {describedby} onchange={() => onchange?.()} />
