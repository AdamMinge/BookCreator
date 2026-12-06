<script lang="ts">
  import type { FormatPresetInfo, StylePresetInfo } from '../lib/types'

  type Item = FormatPresetInfo | StylePresetInfo

  let {
    label,
    name,
    kind,
    items,
    value,
    onchange,
    error = null,
  }: {
    label: string
    name: string
    kind: 'format' | 'style'
    items: Item[]
    value: string
    onchange: (id: string) => void
    error?: string | null
  } = $props()

  // A sample picture that cannot be loaded gives way to the colours, like a style with no sample.
  let broken = $state<Record<string, boolean>>({})
  const sampleOf = (item: Item): string | null =>
    'sample_url' in item && item.sample_url && !broken[item.id] ? item.sample_url : null

  function shape(item: Item): { w: number; h: number } | null {
    if (!('page_sizes' in item)) return null
    const size = item.page_sizes[item.default_page_size] ?? Object.values(item.page_sizes)[0]
    if (!size) return null
    const [w, h] = size
    const scale = 56 / Math.max(w, h)
    return { w: Math.round(w * scale), h: Math.round(h * scale) }
  }
</script>

<fieldset class="picker" aria-describedby={error ? `${name}-error` : undefined}>
  <legend>{label}</legend>
  <div class="grid">
    {#each items as item (item.id)}
      {@const box = shape(item)}
      {@const sample = sampleOf(item)}
      <label class="option" class:selected={item.id === value}>
        <input
          type="radio"
          {name}
          value={item.id}
          checked={item.id === value}
          onchange={() => onchange(item.id)}
        />
        <span class="thumb" aria-hidden="true">
          {#if box}
            <span class="page" style:width="{box.w}px" style:height="{box.h}px"></span>
          {:else if sample}
            <img src={sample} alt="" loading="lazy" onerror={() => (broken[item.id] = true)} />
          {:else if 'palette' in item}
            {#each item.palette.slice(0, 5) as colour}
              <span class="swatch" style:background={colour}></span>
            {/each}
          {/if}
        </span>
        <span class="text">
          <span class="name">{item.name}</span>
          {#if 'kind' in item}<span class="badge">{item.kind === 'comic' ? 'Comic' : 'Picture book'}</span>{/if}
          <span class="desc">{item.description}</span>
        </span>
      </label>
    {/each}
  </div>
  {#if error}<p id="{name}-error" class="error" role="alert">{error}</p>{/if}
</fieldset>

<style>
  .picker {
    border: 0;
    padding: 0;
    margin: 0;
    min-inline-size: 0;
  }
  legend {
    font-weight: 600;
    font-size: 0.9rem;
    padding: 0;
    margin-bottom: 0.5rem;
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(15rem, 1fr));
    gap: 0.75rem;
  }
  .option {
    position: relative;
    display: grid;
    grid-template-columns: 4.5rem 1fr;
    gap: 0.85rem;
    align-items: center;
    padding: 0.8rem;
    border: 2px solid var(--line);
    border-radius: var(--radius);
    background: var(--surface);
    cursor: pointer;
  }
  .option:hover {
    border-color: var(--line-strong);
  }
  .option.selected {
    border-color: var(--accent);
    background: var(--accent-soft);
  }
  /* The radio stays in the page for the keyboard and screen readers; the card shows it. */
  input {
    position: absolute;
    opacity: 0;
    inset: 0;
    margin: 0;
    cursor: pointer;
  }
  .option:has(input:focus-visible) {
    outline: 3px solid var(--focus);
    outline-offset: 2px;
  }
  .thumb {
    height: 4.5rem;
    border-radius: var(--radius-sm);
    background: var(--surface-2);
    display: flex;
    align-items: center;
    justify-content: center;
    flex-wrap: wrap;
    overflow: hidden;
  }
  .page {
    background: var(--surface);
    border: 1px solid var(--line-strong);
    box-shadow: 2px 2px 0 var(--line);
  }
  .thumb img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .swatch {
    flex: 1 1 100%;
    height: 20%;
    min-height: 0.75rem;
  }
  .text {
    display: grid;
    gap: 0.15rem;
    justify-items: start;
  }
  .name {
    font-weight: 650;
  }
  .desc {
    color: var(--ink-2);
    font-size: 0.85rem;
  }
  .error {
    margin-top: 0.4rem;
    color: var(--danger);
    font-size: 0.875rem;
  }
</style>
