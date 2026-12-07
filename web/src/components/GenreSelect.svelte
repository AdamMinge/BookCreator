<script lang="ts">
  import { tick } from 'svelte'
  import { GENRES, isListedGenre } from '../lib/genres'
  import Select from './Select.svelte'

  let {
    id,
    value = $bindable(),
    name = undefined,
    describedby = undefined,
    onchange = undefined,
  }: {
    /** The dropdown's id: an external `<label for={id}>` names it. */
    id: string
    /** A listed genre's id ("horror"), or the author's own words for one. */
    value: string
    /** The text box's name, for a form that listens to its fields' input. */
    name?: string
    describedby?: string
    /** Called after a genre was chosen from the list. */
    onchange?: () => void
  } = $props()

  const OTHER = '\u0000other' // never a genre: only the dropdown's "Other…" row
  // "Other…" stays chosen while the author types, even if what is typed is a listed genre's id.
  // svelte-ignore state_referenced_locally
  let other = $state(value.trim() !== '' && !isListedGenre(value))
  const choice = $derived(other ? OTHER : value)
  const options = [...GENRES.map((g) => ({ value: g.id, label: g.label })), { value: OTHER, label: 'Other…' }]
  const otherId = $derived(`${id}-other`)

  async function chosen(next: string): Promise<void> {
    other = next === OTHER
    value = other ? '' : next
    onchange?.()
    if (other) {
      await tick()
      document.getElementById(otherId)?.focus()
    }
  }
</script>

<Select {id} value={choice} {options} {describedby} placeholder="Choose a genre" onchange={chosen} />
{#if other}
  <label class="other-label" for={otherId}>Your genre</label>
  <input id={otherId} {name} class="input" maxlength="60" bind:value placeholder="For example: cosy crime" />
{/if}

<style>
  .other-label {
    margin-top: 0.4rem;
    font-weight: 600;
    font-size: 0.9rem;
  }
</style>
