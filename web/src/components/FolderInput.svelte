<script lang="ts">
  import { onMount } from 'svelte'
  import { canChooseFolder, chooseFolder } from '../lib/desktop'

  let {
    id,
    name,
    value = $bindable(''),
    invalid = false,
    describedby,
    placeholder,
    onkeydown,
  }: {
    id: string
    name: string
    value?: string
    invalid?: boolean
    describedby?: string
    placeholder?: string
    onkeydown?: (event: KeyboardEvent) => void
  } = $props()

  let input: HTMLInputElement
  let available = $state(false)

  onMount(() => {
    available = canChooseFolder()
    const ready = () => (available = canChooseFolder())
    window.addEventListener('pywebviewready', ready)
    return () => window.removeEventListener('pywebviewready', ready)
  })

  async function browse(): Promise<void> {
    const picked = await chooseFolder(value)
    if (picked === null) return
    // an input event, so the box and any form around it see the change as if it were typed
    input.value = picked
    input.dispatchEvent(new Event('input', { bubbles: true }))
  }
</script>

<div class="folder">
  <input
    bind:this={input}
    {id}
    {name}
    class="input"
    bind:value
    {placeholder}
    {onkeydown}
    aria-invalid={invalid}
    aria-describedby={describedby}
    autocomplete="off"
  />
  {#if available}
    <button type="button" class="btn" onclick={browse}>Browse…</button>
  {/if}
</div>

<style>
  .folder {
    display: flex;
    gap: 0.5rem;
  }
  .folder .input {
    flex: 1;
    width: auto;
    min-width: 0;
  }
</style>
