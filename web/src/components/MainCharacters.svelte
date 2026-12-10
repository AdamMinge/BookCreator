<script lang="ts">
  import { createAction } from '../lib/action.svelte'
  import { api } from '../lib/api'
  import type { BookPayload, Character } from '../lib/types'
  import FormField from './FormField.svelte'
  import Select from './Select.svelte'

  // The people and animals the author wants the story to be about, named before it is written. All of it is
  // optional: what is left out here is filled in from the finished story, and anyone else the
  // story needs is found in it.
  let {
    book,
    characters,
    written,
    disabled,
    onbook,
  }: {
    book: BookPayload
    /** The author's own characters, without those found in the story. */
    characters: Character[]
    /** The story is written: who is in it is then changed in Characters. */
    written: boolean
    disabled: boolean
    onbook: (payload: BookPayload) => void
  } = $props()

  const KINDS = [
    { value: 'human', label: 'Person' },
    { value: 'animal', label: 'Animal' },
    { value: 'talking', label: 'Animal that talks' },
    { value: 'other', label: 'Something else' },
  ]
  const DESCRIPTION_MAX = 600

  const base = $derived(`/books/${encodeURIComponent(book.spec.id)}`)
  let name = $state('')
  let kind = $state('human')
  let words = $state('')
  const act = createAction()
  const off = $derived(disabled || act.working)

  const kindOf = (c: Character) =>
    KINDS.find((k) => k.value === (c.kind === 'animal' && c.animal_body === 'storybook' ? 'talking' : c.kind))?.label ?? ''

  /** Add what is typed. True when there is nothing left to add. */
  export async function add(): Promise<boolean> {
    if (!name.trim()) return true
    const payload = await act.run(() =>
      api.post<BookPayload>(`${base}/characters`, {
        name: name.trim(),
        kind: kind === 'talking' ? 'animal' : kind,
        description: words.trim(),
        ...(kind === 'talking' ? { animal_body: 'storybook' } : {}),
      }),
    )
    if (!payload) return false
    name = ''
    words = ''
    kind = 'human'
    onbook(payload)
    return true
  }

  const remove = (id: string) =>
    act.run(async () => onbook(await api.del<BookPayload>(`${base}/characters/${encodeURIComponent(id)}`)))

  const onenter = (e: KeyboardEvent) => {
    if (e.key !== 'Enter') return
    e.preventDefault()
    void add()
  }
</script>

<section class="card main" aria-label="Main characters">
  <h2>Main characters <span class="muted optional">optional</span></h2>
  <p class="muted">
    Name who the story should be about, with a few words on each. The story adds anyone else it needs, and what you leave out is filled in from it.
  </p>
  {#if characters.length > 0}
    <ul>
      {#each characters as c (c.id)}
        <li>
          <span class="who"><strong>{c.name}</strong> <span class="muted">{kindOf(c)}{c.description ? `: ${c.description}` : ''}</span></span>
          {#if written}
            <a class="btn small" href="#/book/{encodeURIComponent(book.spec.id)}/characters?focus={encodeURIComponent(`character/${c.id}`)}" aria-label="Open {c.name}">Open</a>
          {:else}
            <button type="button" class="btn small quiet" aria-label="Remove {c.name}" disabled={off} onclick={() => remove(c.id)}>Remove</button>
          {/if}
        </li>
      {/each}
    </ul>
  {/if}
  <div class="new">
    <FormField label="Name" id="mc-name">
      {#snippet children({ id })}
        <input {id} class="input" maxlength="100" bind:value={name} disabled={off} onkeydown={onenter} />
      {/snippet}
    </FormField>
    <FormField label="Kind" id="mc-kind">
      {#snippet children({ id })}
        <Select {id} bind:value={kind} options={KINDS} disabled={off} />
      {/snippet}
    </FormField>
    <FormField label="A few words" id="mc-words">
      {#snippet children({ id })}
        <input {id} class="input" maxlength={DESCRIPTION_MAX} bind:value={words} disabled={off} placeholder="A curious girl of six with glasses" onkeydown={onenter} />
      {/snippet}
    </FormField>
    <button type="button" class="btn" disabled={off || !name.trim()} onclick={add}>Add character</button>
  </div>
  {#if act.error}<p class="error" role="alert">{act.error}</p>{/if}
</section>

<style>
  .main {
    padding: 1rem 1.25rem;
    display: grid;
    gap: 0.75rem;
  }
  p,
  ul {
    margin: 0;
  }
  .optional {
    font-size: 0.85rem;
    font-weight: 400;
  }
  ul {
    list-style: none;
    padding: 0;
    display: grid;
    gap: 0.4rem;
  }
  li {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 1rem;
  }
  .who {
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .new {
    display: grid;
    grid-template-columns: minmax(8rem, 1fr) 11rem minmax(12rem, 2fr) auto;
    gap: 0.75rem;
    align-items: end;
  }
  .error {
    color: var(--tone-bad-fg);
  }
  @media (max-width: 1000px) {
    .new {
      grid-template-columns: 1fr 11rem;
    }
    .new .btn {
      justify-self: start;
    }
  }
</style>
