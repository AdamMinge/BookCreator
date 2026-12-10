<script lang="ts">
  import { PAGE_TEXT_HINT, PAGE_TEXTS, PICTURES_EVERY, PICTURES_EVERY_HINT } from '../lib/choices'
  import FormField from './FormField.svelte'
  import Select from './Select.svelte'

  // How much text a picture-book page has and how often a page has a picture: two fields of the
  // New book screen, of Settings (for new books) and of a book's own settings.
  let {
    prefix,
    pageText = $bindable(),
    picturesEvery = $bindable(),
    note = '',
    onchange = undefined,
  }: {
    /** Starts the ids of the two controls. */
    prefix: string
    pageText: string
    picturesEvery: string
    /** Added to both hints (when a change takes effect). */
    note?: string
    onchange?: (field: 'pageText' | 'picturesEvery') => void
  } = $props()

  const hint = (text: string) => (note ? `${text} ${note}` : text)
</script>

<FormField label="Text on a page" id="{prefix}-page-text" hint={hint(PAGE_TEXT_HINT)}>
  {#snippet children({ id, describedby })}
    <Select {id} bind:value={pageText} options={PAGE_TEXTS.map((t) => ({ value: t.id, label: t.label }))} {describedby} onchange={() => onchange?.('pageText')} />
  {/snippet}
</FormField>
<FormField label="Pictures" id="{prefix}-pictures-every" hint={hint(PICTURES_EVERY_HINT)}>
  {#snippet children({ id, describedby })}
    <Select {id} bind:value={picturesEvery} options={PICTURES_EVERY.map((t) => ({ value: t.id, label: t.label }))} {describedby} onchange={() => onchange?.('picturesEvery')} />
  {/snippet}
</FormField>
